"""Loopback AudioSocket relay with a read-only live stream for the portal."""

import asyncio
from uuid import UUID


async def read_frame(reader):
    header = await reader.readexactly(3)
    payload = await reader.readexactly(int.from_bytes(header[1:], "big"))
    return header, payload


class CallListeners:
    def __init__(self):
        self.calls = {}

    @staticmethod
    def stop_listener(queue):
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)

    async def listen(self, job_id):
        listeners = self.calls.get(job_id)
        if listeners is None or len(listeners) >= 4:
            return
        queue = asyncio.Queue(maxsize=25)
        listeners.add(queue)
        try:
            while (frame := await queue.get()) is not None:
                yield frame
        finally:
            listeners.discard(queue)

    def publish(self, job_id, kind, payload):
        listeners = self.calls.get(job_id)
        if not listeners:
            return
        packet = bytes([kind]) + len(payload).to_bytes(2, "big") + payload
        for queue in tuple(listeners):
            if queue.full():
                self.stop_listener(queue)
                listeners.remove(queue)
            else:
                queue.put_nowait(packet)

    def finish(self, job_id):
        for queue in self.calls.pop(job_id, ()):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(None)


class CallAudio(CallListeners):
    def __init__(self, upstream_port):
        super().__init__()
        self.upstream_port = upstream_port
        self.connections = set()

    async def relay(self, reader, writer):
        task = asyncio.current_task()
        if len(self.connections) >= 16:
            writer.close()
            return
        self.connections.add(task)
        upstream = None
        call_id = None
        listeners = set()

        async def forward(source, sink, direction):
            while True:
                header, payload = await read_frame(source)
                sink.write(header + payload)
                await asyncio.wait_for(sink.drain(), timeout=5)
                if 0x10 <= header[0] <= 0x18 and payload and len(payload) % 2 == 0:
                    self.publish(call_id, header[0] | direction, payload)
                if header[0] == 0:
                    return

        try:
            header, payload = await asyncio.wait_for(read_frame(reader), timeout=5)
            if header[0] != 1 or len(payload) != 16:
                return
            candidate = UUID(bytes=payload).hex
            if candidate in self.calls:
                return
            self.calls[candidate] = listeners
            call_id = candidate
            upstream_reader, upstream = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", self.upstream_port), timeout=5,
            )
            upstream.write(header + payload)
            await asyncio.wait_for(upstream.drain(), timeout=5)
            pumps = [asyncio.create_task(forward(reader, upstream, 0)),
                     asyncio.create_task(forward(upstream_reader, writer, 0x80))]
            try:
                await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for pump in pumps:
                    pump.cancel()
                await asyncio.gather(*pumps, return_exceptions=True)
        except (OSError, EOFError, TimeoutError):
            pass
        finally:
            if call_id is not None:
                self.finish(call_id)
            writer.close()
            if upstream is not None:
                upstream.close()
            self.connections.discard(task)

    async def close(self):
        tasks = tuple(self.connections)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

// Controller for the web call page: microphone -> worklet -> WebSocket -> agent, and back to the speaker.
(() => {
  const $ = (id) => document.getElementById(id);
  const token = location.pathname.split('/')[2] || '';
  const ui = {
    status: $('status'), join: $('join'), hangup: $('hangup'), meters: $('meters'), you: $('you'), them: $('them'),
    clock: $('clock'), limit: $('limit'), notes: $('notes'), agent: $('agent'), disclosure: $('disclosure'),
  };
  let context, stream, socket, capture, player, timer, started = 0, ended = false;

  const say = (text, tone = '') => { ui.status.textContent = text; ui.status.dataset.tone = tone; };
  const note = (who, text) => {
    const item = document.createElement('li');
    const name = document.createElement('b');
    name.textContent = who;
    item.append(name, ': ', document.createTextNode(text)); // text nodes only: agent text is never HTML
    ui.notes.append(item);
    ui.notes.scrollTop = ui.notes.scrollHeight;
  };
  const minutes = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;

  function finish(reason, tone = '') {
    if (ended) return;
    ended = true;
    clearInterval(timer);
    if (stream) stream.getTracks().forEach((track) => track.stop());
    if (context) context.close().catch(() => {});
    if (socket && socket.readyState <= 1) socket.close(1000);
    ui.join.hidden = true;
    ui.hangup.hidden = true;
    ui.meters.hidden = true;
    say(reason, tone);
  }

  async function begin(info) {
    ui.join.disabled = true;
    say('Allow the microphone when your browser asks…');
    try {
      if (!window.isSecureContext || !navigator.mediaDevices || !window.AudioWorkletNode) {
        throw new Error('This browser or address cannot use the microphone. Open the link over https in a current browser.');
      }
      context = new AudioContext({ sampleRate: 24000, latencyHint: 'interactive' });
      await context.audioWorklet.addModule('/call-assets/worklet.js');
      stream = await navigator.mediaDevices.getUserMedia({ audio: {
        channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch (error) {
      ui.join.disabled = false;
      const denied = error && (error.name === 'NotAllowedError' || error.name === 'SecurityError');
      say(denied ? 'Microphone access was blocked. Allow it for this site and try again.' : (error.message || 'Could not start audio.'), 'bad');
      return;
    }
    await context.resume();
    say('Connecting…');
    const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
    socket = new WebSocket(`${scheme}//${location.host}/call/${token}/audio`);
    socket.binaryType = 'arraybuffer';
    socket.onmessage = (event) => {
      if (typeof event.data !== 'string') { // agent audio
        if (player) player.port.postMessage({ pcm: event.data }, [event.data]);
        return;
      }
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      if (message.type === 'ready') connected(message);
      else if (message.type === 'clear' && player) player.port.postMessage({ clear: true });
      else if (message.type === 'note') note(message.who, message.text);
      else if (message.type === 'ended') finish(`Call ended: ${message.reason}`);
    };
    socket.onclose = () => finish('Call ended.');
    socket.onerror = () => finish('The connection failed. Check your network and open the link again.', 'bad');
  }

  function connected(message) {
    capture = new AudioWorkletNode(context, 'capture', { numberOfOutputs: 0 });
    player = new AudioWorkletNode(context, 'player', { numberOfInputs: 0, outputChannelCount: [1] });
    context.createMediaStreamSource(stream).connect(capture);
    player.connect(context.destination);
    capture.port.onmessage = (event) => {
      ui.you.value = Math.min(1, event.data.level * 4);
      if (socket.readyState === WebSocket.OPEN && socket.bufferedAmount < 262144) socket.send(event.data.pcm);
    };
    player.port.onmessage = (event) => { ui.them.value = Math.min(1, event.data.level * 4); };
    started = Date.now();
    ui.limit.textContent = `up to ${minutes(message.seconds_limit)}`;
    timer = setInterval(() => { ui.clock.textContent = minutes((Date.now() - started) / 1000); }, 500);
    ui.join.hidden = true;
    ui.hangup.hidden = false;
    ui.meters.hidden = false;
    say('You are on the call. Speak normally.', 'live');
  }

  ui.join.addEventListener('click', () => begin().catch((error) => finish(error.message || 'Could not start the call.', 'bad')));
  ui.hangup.addEventListener('click', () => {
    if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'hangup' }));
    finish('You hung up.');
  });

  async function boot() {
    let info;
    try {
      const response = await fetch(`/call/${token}/state`, { cache: 'no-store' });
      if (!response.ok) throw new Error('bad link');
      info = await response.json();
    } catch {
      return say('This call link is not valid.', 'bad');
    }
    ui.agent.textContent = info.agent === 'echo'
      ? 'Test call: the agent repeats what you say. It is not an AI.'
      : 'You will talk with an AI voice assistant.';
    if (info.agent !== 'echo') ui.disclosure.textContent = 'Your voice is processed by an AI speech service to answer you.';
    if (info.state === 'waiting') {
      ui.join.hidden = false;
      ui.join.focus();
      say(`Your call is ready. This link works once and expires in ${minutes(info.seconds_left)}.`);
    } else if (info.state === 'live') {
      say('This call has already been joined.', 'bad');
    } else {
      say('This call has ended or the link has expired.', 'bad');
    }
  }
  boot();
})();

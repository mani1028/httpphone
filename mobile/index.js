import { AppRegistry, Text, TextInput } from 'react-native'
import { FONT_SCALE_CAP } from './theme'
import App from './App'

if (Text.defaultProps == null) Text.defaultProps = {}
Text.defaultProps.maxFontSizeMultiplier = FONT_SCALE_CAP
if (TextInput.defaultProps == null) TextInput.defaultProps = {}
TextInput.defaultProps.maxFontSizeMultiplier = FONT_SCALE_CAP

AppRegistry.registerComponent('HTTPPhone', () => App)

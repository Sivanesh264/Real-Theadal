// Run inside the frontend folder:  node apply-fixes.cjs
const fs = require('fs');
const path = require('path');

const read = file => fs.readFileSync(file, 'utf8');
function patch(file, marker, edits) {
  const original = read(file);
  if (original.includes(marker)) return console.log('Already done:', file);
  let text = original.replace(/\r\n/g, '\n');
  for (const [find, change] of edits) {
    if (!text.includes(find)) return console.log('NOT CHANGED:', file, '- could not find:', find.split('\n')[0]);
    text = text.replace(find, () => change(find));
  }
  if (!fs.existsSync(file + '.bak')) fs.writeFileSync(file + '.bak', original);
  fs.writeFileSync(file, original.includes('\r\n') ? text.replace(/\n/g, '\r\n') : text);
  console.log('Updated:', file);
}
const after = extra => found => found + extra;
const before = extra => found => extra + found;

for (const [from, to] of [['mobile-fixes.css', 'src/mobile-fixes.css'], ['voice.js', 'src/utils/voice.js']]) {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  fs.copyFileSync(path.join(__dirname, from), to);
  console.log('Copied:', to);
}

patch('src/main.jsx', 'mobile-fixes.css', [
  ["import { startMotion } from './motion';", before("import './mobile-fixes.css';\n")],
]);

patch('src/components/PortalLayout.jsx', 'app-footer', [
  ["import Brand from './Brand';", after("\nimport footerLogo from '../assets/theadal-logo.png';")],
  ['<Outlet />\n      </div>', after("\n      {location.pathname === '/dashboard' && <footer className=\"app-footer\"><img src={footerLogo} alt=\"Theadal\" /><span>© {new Date().getFullYear()} THEADAL.IN</span></footer>}")],
]);

const nativeVoice = `const startNativeVoice = async () => {
    if (listening) { stopNative(); return; }
    cancelRef.current = false;
    setVoiceError(''); setListening(true);
    try {
      const text = await listenNative(activeLanguage.speech);
      if (text && !cancelRef.current) { setInput(text); askRef.current(text); }
    } catch (err) {
      if (!cancelRef.current) setVoiceError(err?.message || 'Voice input failed. Please try again.');
    } finally {
      beep(false);
      setListening(false);
    }
  };
  `;

patch('src/pages/WorkspacePages.jsx', 'utils/voice', [
  ['import ', before("import { beep, isNativeApp, listenNative, stopNative } from '../utils/voice';\n")],
  ['const recognitionRef = useRef(null);', after('\n  const askRef = useRef(null);\n  const cancelRef = useRef(false);')],
  ['const chooseLanguage = id => {', after('\n    cancelRef.current = true;')],
  ['active = false;\n      try { recognitionRef', before('cancelRef.current = true;\n      ')],
  ['if (!question || busy) return;\n    if (listening) {', after('\n      cancelRef.current = true;\n      if (isNativeApp()) stopNative();')],
  ['const voiceErrorText = (code) => {', before('askRef.current = ask;\n  ')],
  ['recognition.onresult = event => {', before("let heard = '';\n    ")],
  ['setInput(transcript.trim());', after('\n      heard = transcript.trim();')],
  ['recognition.onerror = event => {', after("\n      if (event.error !== 'aborted') heard = '';")],
  ["startRecognitionSession('en-US', true);\n        return;\n      }", after('\n      beep(false);\n      if (heard && !cancelRef.current) askRef.current(heard);')],
  ['recognition.start();', found => 'cancelRef.current = false;\n      if (!retriedLang) beep(true);\n      ' + found],
  ['const startVoice = async () => {', found => nativeVoice + found + '\n    if (isNativeApp()) return startNativeVoice();'],
]);

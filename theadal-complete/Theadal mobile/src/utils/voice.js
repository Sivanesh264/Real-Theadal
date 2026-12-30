import { Capacitor } from '@capacitor/core';
import { SpeechRecognition } from '@capacitor-community/speech-recognition';

export const isNativeApp = () => Capacitor.isNativePlatform();

let context;
// Two short tones: rising when the mic turns on, falling when it turns off.
export function beep(on) {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    context = context || new AudioCtx();
    context.resume();
    (on ? [660, 990] : [990, 660]).forEach((frequency, i) => {
      const tone = context.createOscillator();
      const gain = context.createGain();
      const start = context.currentTime + i * 0.09;
      tone.frequency.value = frequency;
      gain.gain.setValueAtTime(0.2, start);
      gain.gain.exponentialRampToValueAtTime(0.001, start + 0.085);
      tone.connect(gain).connect(context.destination);
      tone.start(start);
      tone.stop(start + 0.09);
    });
  } catch { /* Sound is optional. */ }
}

// Android app: resolves with the spoken text once the person stops speaking.
export async function listenNative(language) {
  const { available } = await SpeechRecognition.available();
  if (!available) throw new Error('Speech recognition is not available on this phone.');
  const permission = await SpeechRecognition.requestPermissions();
  if (permission.speechRecognition !== 'granted') throw new Error('Allow the microphone permission and try again.');
  beep(true);
  await new Promise(resolve => setTimeout(resolve, 220));
  const { matches } = await SpeechRecognition.start({ language, maxResults: 1, partialResults: false, popup: false });
  return matches?.[0]?.trim() || '';
}

export const stopNative = () => { SpeechRecognition.stop(); };

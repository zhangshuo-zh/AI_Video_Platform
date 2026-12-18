// Six-second local demo. Seeded synthesis makes reloading the example reproducible.
import { rate, wavBlob } from './foley-render.js';

export function rainSources(recipe) {
  let state = 6619;
  const noise = () => ((state = (Math.imul(state, 1664525) + 1013904223) >>> 0) / 2**31) - 1;
  const tone = (hz, t) => Math.sin(2 * Math.PI * hz * t);
  const count = Math.round(recipe.duration * rate);
  const signals = Object.fromEntries(Object.keys(recipe.tracks)
    .map((name) => [name, new Float64Array(count * 2)]));
  const { rain, room, thunder } = signals;
  let hiss = 0, rumble = 0;
  for (let i = 0; i < count; i++) {
    const t = i / rate;
    hiss = .77 * hiss + .23 * noise();
    rumble = .987 * rumble + .013 * noise();
    rain[2*i] = rain[2*i+1] = hiss * (.7 + .18 * tone(.37, t));
    room[2*i] = room[2*i+1] = .16 * tone(98, t) + .04 * tone(196, t) + .07 * noise();
    const swell = Math.min(1, Math.max(0, (t-3.15)/.36));
    thunder[2*i] = thunder[2*i+1] = swell * (.12 * tone(49, t) + rumble);
  }
  for (const cue of recipe.cues) {
    const [start, end] = cue.source.map((s) => Math.round(s * rate));
    const track = signals[cue.track];
    for (let i = start; i < end; i++) {
      const t = (i - start) / rate;
      const sound = cue.track === 'cup'
        ? (.43*tone(1318, t) + .19*tone(2032, t)) * Math.exp(-10*t)
        : (.56*tone(101, t) + .31*noise()) * Math.exp(-21*t);
      track[2*i] = track[2*i+1] = sound * Math.min(1, t/.004);
    }
  }
  return Object.fromEntries(Object.entries(signals).map(([key, output]) =>
    [key, new File([wavBlob({ output, gain: 1 })], recipe.tracks[key].file, {type: 'audio/wav'})]));
}

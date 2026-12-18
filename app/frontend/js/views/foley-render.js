// The browser and tools/render_foley.py use the same 48 kHz timeline.
export const rate = 48000;
const clip = (x) => Math.max(0, Math.min(1, x));
export function renderFoley(recipe, groups, inputs, solo) {
  const channels = Object.entries(groups).filter(([name]) => !solo || name === solo);
  const needed = new Set(channels.flatMap(([, group]) => group.members));
  const count = Math.round(recipe.duration * rate);
  const tracks = {};
  for (const [name, settings] of Object.entries(recipe.tracks)) {
    if (!needed.has(name)) continue;
    const source = inputs[name];
    if (source.length !== count * 2) throw new Error(name + ' 的时长与清单不符');
    let peak = 0;
    for (let start = 0; start < source.length; start += 2400) {
      let sum = 0;
      for (let i = start; i < Math.min(source.length, start + 2400); i++) sum += source[i] ** 2;
      peak = Math.max(peak, Math.sqrt(sum / 2400));
    }
    const gain = peak ? 10 ** (settings.level_db / 20) / peak : 1;
    const track = Float64Array.from(source, (value) => value * gain);
    if (settings.width) {
      const [delay, spread] = settings.width;
      const mid = Float64Array.from({length: count}, (_, i) => (track[2*i]+track[2*i+1])/2);
      for (let i = 0; i < count; i++) {
        const side = spread * (mid[i] - (mid[i-delay] ?? 0));
        track[2*i] = mid[i] + side;
        track[2*i+1] = mid[i] - side;
      }
    }
    tracks[name] = track;
  }
  const moves = [];
  for (const cue of recipe.cues) {
    if (cue.at === cue.original_at || !needed.has(cue.track)) continue;
    const [start, end] = cue.source.map((time) => Math.round(time*rate));
    const target = start + Math.round((cue.at-cue.original_at)*rate);
    if (start < 0 || end <= start || end > count || target < 0 || target+end-start > count) {
      throw new Error(cue.id + ' 超出时间线');
    }
    moves.push({track: tracks[cue.track], start, end, target,
      samples: tracks[cue.track].slice(2*start, 2*end)});
  }
  for (const {track,start,end} of moves) track.fill(0, 2*start, 2*end);
  for (const {track,samples,target} of moves) {
    const ramp = Math.min(120, samples.length/4);
    for (let j = 0; j < samples.length; j++) {
      const edge = Math.min(Math.floor(j/2), Math.floor((samples.length-1-j)/2));
      track[2*target+j] += samples[j] * (ramp > 1 ? clip(edge/(ramp-1)) : 1);
    }
  }

  const [dipStart, dipRelease, dipEnd, dipAttack, depth] = recipe.ambience_dip;
  const buses = channels.map(([, group]) => ({
    ...group, samples: group.members.map((name) => tracks[name]),
  }));
  const output = new Float64Array(count*2);
  let peak = 0;
  for (let i = 0; i < count; i++) {
    const t = i/rate;
    let duckDb = 0;
    for (const cue of recipe.cues) {
      if (!cue.duck) continue;
      const [db, span, attack, release] = cue.duck;
      const relative = t - (cue.at + (cue.duck_offset ?? 0));
      duckDb += db * (attack === undefined ? Math.exp(-.5*(relative/span)**2)
        : clip(relative/attack)*clip((span-relative)/release));
    }
    const ambience = (1-depth*clip((t-dipStart)/dipAttack)*clip((dipEnd-t)/dipRelease))*10**(-duckDb/20);
    const edge = clip(t/.025)*clip((recipe.duration-t)/.4);
    for (const {samples, duck, tail} of buses) {
      let gain = duck ? ambience : 1;
      if (tail) gain *= (.5+.5*Math.cos(Math.PI*clip((t-tail[0])/tail[1])))**.8;
      let left = 0, right = 0;
      for (const sample of samples) {
        left += sample[2*i];
        right += sample[2*i+1];
      }
      output[2*i] += left * gain;
      output[2*i+1] += right * gain;
    }
    output[2*i] *= edge;
    output[2*i+1] *= edge;
    peak = Math.max(peak, Math.abs(output[2*i]), Math.abs(output[2*i+1]));
  }
  return {output, gain: (peak ? .72/peak : 1)*10**((recipe.master_gain_db ?? 0)/20)};
}

export function wavBlob({output, gain}) {
  const bytes = new ArrayBuffer(44+output.length*2);
  const view = new DataView(bytes);
  const tag = (offset, text) => [...text].forEach((char,i) => view.setUint8(offset+i,char.charCodeAt(0)));
  tag(0,'RIFF'); view.setUint32(4,bytes.byteLength-8,true);
  tag(8,'WAVE'); tag(12,'fmt '); view.setUint32(16,16,true);
  view.setUint16(20,1,true); view.setUint16(22,2,true);
  view.setUint32(24,rate,true); view.setUint32(28,rate*4,true);
  view.setUint16(32,4,true); view.setUint16(34,16,true);
  tag(36,'data'); view.setUint32(40,output.length*2,true);
  output.forEach((value,i) => view.setInt16(44+i*2,Math.max(-1,Math.min(1,value*gain))*32767,true));
  return new Blob([bytes],{type:'audio/wav'});
}

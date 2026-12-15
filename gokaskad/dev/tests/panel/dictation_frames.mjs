// Drive both clocks without a microphone, network, or a real-minute wait.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";

const source = file => readFileSync(new URL("../../lib/kaskad/panel/static/" + file,import.meta.url),"utf8");
const tick = () => new Promise(done => setImmediate(done));

// Device sample rates produce the same 50 PCM frames/s as the capture loop expects.
for (const sampleRate of [16000,44100,48000]) {
  let Mic;
  const frames = [];
  runInNewContext(source("ai-mic-worklet.js"), {
    sampleRate, AudioWorkletProcessor:class {}, registerProcessor:(_name, processor) => { Mic = processor; }
  });
  const mic = new Mic();
  mic.port = {postMessage:frame => frames.push(frame)};
  for (let i = 0; i < sampleRate; i+=128) mic.process([[new Float32Array(Math.min(128,sampleRate-i)).fill(0.5)]]);
  assert.equal(frames.length,50);
  assert(frames.every(f => f.byteLength === 640 && f[0] === 16384));
}

function fixture({upload, consent = true, lang = "ru"} = {}) {
  const state = {calls:[], tracks:0, ended:[], field:"Seed", pending:0, peak:0, notices:[]};
  const track = {addEventListener(){},stop(){state.tracks--;}};
  const field = new EventTarget();
  field.value = state.field;
  field.setRangeText = (suffix,start) => { field.value = field.value.slice(0,start) + suffix; };
  state.edit = text => { field.value = text; field.dispatchEvent(new Event("input")); };
  const window = {
    AudioContext:class {
      audioWorklet = {addModule:async () => {}};
      async close() {}
      async resume() {}
      createMediaStreamSource() { return {connect:node => node}; }
    },
    AudioWorkletNode:class {
      constructor() { state.port = this.port = {}; }
      connect() {}
      disconnect() {}
    },
    confirm:() => consent,
    SpeechRecognition:class {
      start() { state.speech = this; }
      stop() { this.onend(); }
      abort() {}
    }
  };
  const navigator = {mediaDevices:{async getUserMedia() {
    state.tracks++;
    return {getTracks:() => [track], getAudioTracks:() => [track]};
  }}};
  runInNewContext(source("ai-dictation.js"), {
    window,navigator,AudioWorkletNode:window.AudioWorkletNode,document:{currentScript:{src:"http://localhost/ai-dictation.js"}},
    setTimeout,clearTimeout,URL,Blob,AbortController
  });
  const draft = window.KaskadDictation({
    field,lang,browserConsent:"Speech?",
    async transcribe(blob,signal) {
      state.calls.push(blob);
      state.peak = Math.max(++state.pending,state.peak);
      try { return upload ? await upload(state.calls.length,signal) : "word" + state.calls.length; }
      finally { state.pending--; }
    },
    onStatus:label => state.notices.push(label),
    onText:() => {},onEnd:reason => state.ended.push(reason)
  });
  state.feed = async (n,power = 500) => {
    for (let i = 0; i < n; ++i) state.port.onmessage?.({data:new Int16Array(320).fill(power)});
    await tick();
  };
  state.field = field;
  return Object.assign(state,draft);
}

const enabled = {available:true};
{
  const d = fixture();
  await d.start(enabled);
  await d.feed(600,0);
  assert.equal(d.calls.length,0);
  await d.feed(50);
  await d.feed(500,0);
  assert.equal(d.calls.length,1);
  assert.equal(d.field.value,"Seed word1");
  await d.feed(38);
  await d.feed(50,0);
  assert.equal(d.field.value,"Seed word1 word2");
  d.stop();
  assert.equal(d.calls.length,2);
  assert.equal(d.tracks,0);
}
{
  const d = fixture();
  await d.start(enabled);
  for (let i = 0; i < 60; ++i) await d.feed(50);
  assert.deepEqual(d.ended,[""]);
  assert.equal(d.peak,1);
  assert.equal(d.tracks,0);
  assert.equal(d.calls.length,16);
  assert.equal(d.calls.reduce((n,b) => n+b.size-44,0),3060*640);
  assert.equal(d.field.value,"Seed " + Array.from({length:15},(_,i) => "word"+(i+2)).join(" "));
}
{
  let unlock;
  const d = fixture({upload:n=>n===1?new Promise(resolve=>{unlock=resolve;}):"item"+n});
  await d.start(enabled);
  await d.feed(3000);
  assert.equal(d.tracks,0);
  assert.equal(d.calls.length,1);
  unlock("interim");
  await tick();
  assert.deepEqual(d.ended,[""]);
  assert.equal(d.peak,1);
  assert(d.calls.every(b => b.size <= 1048576));
  assert.equal(d.field.value,"Seed item2 item3");
}
{
  let unlock;
  const d = fixture({upload:n=>n===2?new Promise(resolve=>{unlock=resolve;}):"item"+n});
  await d.start(enabled);
  await d.feed(200);
  await tick();
  d.edit("Seed corrected");
  d.stop();
  unlock("stale");
  await tick();
  assert.equal(d.field.value,"Seed corrected item3");
  assert.equal(d.calls[2].size,140*640+44);
  assert.deepEqual(d.ended,[""]);
}
{
  const d = fixture();
  await d.start(enabled);
  await d.feed(60);
  d.edit("New draft word1");
  d.cancel(true);
  assert.equal(d.field.value,"New draft");
  assert.equal(d.tracks,0);
}
{
  const d = fixture({upload:() => {throw Object.assign(Error("silence"),{status:422});}});
  await d.start(enabled);
  for (let i = 0; i < 60; ++i) await d.feed(50);
  assert.deepEqual(d.ended,["empty"]);
  assert.equal(d.field.value,"Seed");
  assert.equal(d.calls.reduce((n,b) => n+b.size-44,0),3060*640);
}
{
  const d = fixture({upload:n => {if (n===1) throw TypeError("offline"); return "recovered";}});
  await d.start(enabled);
  await d.feed(60);
  assert(d.notices.includes("after"));
  d.stop();
  await tick();
  assert.deepEqual(d.ended,[""]);
  assert.equal(d.field.value,"Seed recovered");
}
{
  const d = fixture({upload:() => {throw Object.assign(Error("budget"),{status:429});}});
  await d.start(enabled);
  await d.feed(100);
  assert.equal(d.calls.length,1);
  assert.equal(d.tracks,0);
  assert.equal(d.field.value,"Seed");
  assert.deepEqual(d.ended,["failed"]);
}
{
  const d = fixture();
  await d.start({available:false,budget_exhausted:true});
  assert.deepEqual(d.ended,["limit"]);
  assert.equal(d.tracks,0);
  assert(!d.speech);
}
{
  const d = fixture({consent:false});
  await d.start({available:false,configured:false});
  assert(!d.speech);
  assert.equal(d.tracks,0);
}
for (const lang of ["ru","en"]) {
  const d = fixture({lang});
  await d.start({available:false,configured:false});
  assert.equal(d.speech.lang,lang==="en"?"en-US":"ru-RU");
  assert(d.speech.interimResults);
  const result = (transcript,isFinal=false) => Object.assign([{transcript}],{isFinal});
  d.speech.onresult({results:[result("One")]});
  d.speech.onresult({results:[result("One.",true),result("Two")]});
  assert.equal(d.field.value,"Seed One. Two");
  d.speech.onresult({results:[result("One.",true),result("Two!",true)]});
  d.stop();
  assert.equal(d.field.value,"Seed One. Two!");
  assert.equal(d.calls.length,0);
}

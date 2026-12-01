import { test } from 'node:test';
import assert from 'node:assert/strict';
import { decodeTxtFile } from '../static/import-utils.mjs';

function file(bytes, name='names.txt') {
  const data=Uint8Array.from(bytes);
  return {name,size:data.byteLength,arrayBuffer:async()=>data.buffer};
}

test('UTF-8 TXT preserves one account per line',async()=>{
  const decoded=await decodeTxtFile(file(new TextEncoder().encode('Alpha\r\nBeta\n')));
  assert.equal(decoded.text,'Alpha\r\nBeta\n');
  assert.equal(decoded.encoding,'UTF-8');
});
test('UTF-8 BOM is removed by the decoder',async()=>{
  const decoded=await decodeTxtFile(file([0xef,0xbb,0xbf,0x41,0x42,0x43]));
  assert.equal(decoded.text,'ABC');
});
test('UTF-16 LE and BE files are recognized',async()=>{
  assert.equal((await decodeTxtFile(file([0xff,0xfe,0x41,0,0x42,0]))).text,'AB');
  assert.equal((await decodeTxtFile(file([0xfe,0xff,0,0x41,0,0x42]))).text,'AB');
});
test('legacy GB18030 encoding is recognized',async()=>{
  const decoded=await decodeTxtFile(file([0xd6,0xd0,0xce,0xc4]));
  assert.equal(decoded.text,'中文');
  assert.equal(decoded.encoding,'GB18030');
});
test('large files and wrong extensions are rejected before reading',async()=>{
  await assert.rejects(()=>decodeTxtFile({name:'large.txt',size:1024*1024+1}),/1 MB/);
  await assert.rejects(()=>decodeTxtFile(file([65],'names.csv')),/txt/);
});
test('empty files and malformed UTF-16 are rejected',async()=>{
  await assert.rejects(()=>decodeTxtFile(file([32,10])),/内容为空/);
  await assert.rejects(()=>decodeTxtFile(file([0xff,0xfe,0x41])));
});

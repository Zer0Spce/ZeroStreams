const {test} = require('node:test');
const assert = require('node:assert/strict');
const {catalogueOptions, directHls} = require('../ppv/catalog.cjs');
const home = 'https://example.org/';
test('direct manifests work without an iframe', () => {
  const event = {id:1,name:'Test',m3u8:'https://example.org/live.m3u8?x=1',
    substreams:[{id:2,playlist_full:'https://example.org/alternate.M3U8'},
      {id:3,sources:[{type:'hls',data:'https://example.org/third.m3u8'}]}]};
  const result = catalogueOptions(['1'], new Map([['1',event]]), home);
  assert.equal(result.options.length, 3);
  assert.equal(result.noDirect, 0);
  assert.ok(result.options.every(v=>v.page===home));
  assert.equal(result.options[0].sources[0],event.m3u8);
});
test('restricted parents and variants are skipped', () => {
  const stream = 'https://example.org/live.m3u8';
  const catalog = new Map([['1',{id:1,auth:true,substreams:[{id:2,m3u8:stream}]}],
    ['3',{id:3,substreams:[{id:4,vip_stream:true,m3u8:stream}]}]]);
  const result = catalogueOptions(['1','3'],catalog,home);
  assert.equal(result.restricted,2);
  assert.equal(result.options.length,0);
});
test('only explicit manifest URLs qualify; unsupported embed remains distinct', () => {
  assert.equal(directHls('https://example.org/?file=x.m3u8'),false);
  assert.equal(directHls('https://user:pass@example.org/live.m3u8'),false);
  const event = {id:1,iframe:'https://example.org/player'};
  const result = catalogueOptions(['1'],new Map([['1',event]]),home);
  assert.equal(result.noDirect,1);
  assert.deepEqual(result.options[0].sources,[event.iframe]);
});
test('missing catalogue card is reported rather than silently dropped', () => {
  assert.throws(()=>catalogueOptions(['x'],new Map(),home),/Missing live card/);
});

import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {JSDOM} from 'jsdom';

function page(t) {
  const dom=new JSDOM(`<html lang="en"><div id="consent"></div>
    <button id="settings"></button><button id="accept"></button><button id="reject"></button>
    <form id="invite" data-sitekey="fixture" data-success="Saved" data-error="Error">
    <input type="email" id="email" value="test@example.com">
    <select id="kind"><option value="personal">Personal</option></select>
    <input id="website"><div id="check"></div><button>Join</button><p id="result"></p></form>`,
    {url:'https://damdam.tel/',runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.document.head.append=script=>queueMicrotask(()=>script.onload());
  w.fetch=t.mock.fn(async()=>new Response(null,{status:204}));
  w.eval(readFileSync(new URL('./public-site.js',import.meta.url),'utf8'));
  const submit=()=>w.document.querySelector('form').onsubmit({preventDefault(){}});
  return {w,submit,status:w.document.querySelector('#result')};
}

test('temporary verification failure retries once and sends one verified signup',async t=>{
  const {w,submit,status}=page(t);
  let n=0;
  w.turnstile={render(el,opts){
    n++;
    queueMicrotask(()=>n===1?opts['error-callback']('300030'):opts.callback('response'));
    return 'id';
  },remove(){}};
  await submit();
  assert.equal(n,2);
  assert.equal(w.fetch.mock.callCount(),1);
  assert.equal(status.textContent,'Saved');
});
test('blocked human check keeps the address editable and offers an email link',async t=>{
  const {w,submit,status}=page(t);
  w.document.head.append=script=>queueMicrotask(()=>script.onerror());
  await submit();
  assert.equal(w.fetch.mock.callCount(),0);
  assert.equal(w.document.querySelector('#email').disabled,false);
  assert.match(status.querySelector('a').href,/^mailto:hello@damdam\.tel/);
  assert.doesNotMatch(status.innerHTML,/test@example/);
});
test('an ambiguous post is never retried automatically',async t=>{
  const {w,submit,status}=page(t);
  w.turnstile={render(el,options){queueMicrotask(()=>options.callback('response'));return 'id';},remove(){}};
  w.fetch=t.mock.fn(async()=>{throw Error('offline')});
  await submit();
  assert.equal(w.fetch.mock.callCount(),1);
  assert.match(status.textContent,/confirm/i);
});

// Only known campaign categories cross the analytics boundary, after opt-in.
(() => {
  const $ = selector => document.querySelector(selector);
  const locale = document.documentElement.lang;
  const panel = $('#consent'), settings = $('#settings'), form = $('#invite');
  const key = 'damdam.analytics.v2';
  const blocked = navigator.globalPrivacyControl === true || navigator.doNotTrack === '1';
  let viewed = false, sessionChoice, returnFocus;
  function choice() {
    if (blocked) return false;
    let data = sessionChoice;
    try { data ??= JSON.parse(localStorage.getItem(key)); } catch { /* storage blocked */ }
    return data && data.until > Date.now() && typeof data.ok === 'boolean' ? data.ok : undefined;
  }
  function count(event) {
    if (choice() !== true || !form) return;
    if (event === 'view') {
      if (viewed) return;
      viewed = true;
    }
    const headers={'X-DamDam-Event':locale+'.'+event};
    if(event==='view'){
      const params=new URLSearchParams(location.search);
      const categories=['source','medium','campaign'].map((key,i)=>{
        const value=(params.get('utm_'+key)||'').toLowerCase();
        return CAMPAIGNS[i].includes(value)?value:(value?'other':'none');
      });
      if(categories.some(x=>x!=='none'))headers['X-DamDam-Campaign']=categories.join('.');
    }
    fetch('/metrics',{method:'POST',credentials:'omit',referrerPolicy:'no-referrer',
      keepalive:true,headers}).catch(()=>{});
  }
  function sync() {
    panel.hidden = choice() !== undefined;
    settings.setAttribute('aria-expanded',String(!panel.hidden));
    count('view');
  }
  function decide(ok) {
    if (!blocked) {
      const value = {ok, until:Date.now()+180*86400000};
      try { localStorage.setItem(key,JSON.stringify(value)); sessionChoice=undefined; }
      catch { sessionChoice=value; }
    }
    sync();
    returnFocus?.focus({preventScroll:true});
    returnFocus=undefined;
  }
  settings.hidden=false;
  settings.setAttribute('aria-controls','consent');
  if (blocked) {
    const note=panel.querySelector('span');
    note.textContent=note.dataset.privacy;
    $('#accept').hidden=true;
    $('#reject').textContent='OK';
  }
  settings.onclick=()=>{
    returnFocus=settings;
    panel.hidden=false;
    settings.setAttribute('aria-expanded','true');
    $('#reject').focus({preventScroll:true});
  };
  $('#accept').onclick=()=>decide(true);
  $('#reject').onclick=()=>decide(false);
  window.addEventListener('storage',e=>{if(!e.key || e.key===key)sync();});
  window.addEventListener('pageshow',sync);
  sync();
  // Keep keyboard focus above the non-modal footer, including at high zoom.
  document.addEventListener('focusin',e=>{
    if (!panel.hidden && !panel.contains(e.target) && e.target.getBoundingClientRect().bottom>panel.getBoundingClientRect().top)
      e.target.scrollIntoView({block:'center'});
  });
  if (!form) return;
  const email=$('#email'),kind=$('#kind'),button=form.querySelector('button'),status=$('#result');
  form.hidden=false;
  for(const a of document.querySelectorAll('a[data-kind]')) {
    a.onclick=()=>{
      kind.value=a.dataset.kind;
      count(kind.value==='team'?'pilot':'access');
    };
  }
  for(const a of document.querySelectorAll('a[href^="mailto:"]')) a.onclick=()=>count('contact');
  const fr=locale==='fr';
  const messages=fr?{
    check:'Terminez la vérification ci-dessous.',
    blocked:'Vérification indisponible. Autorisez challenges.cloudflare.com ou essayez un autre navigateur.',
    retry:'Nouvelle tentative de vérification…',
    verify:'La vérification a échoué. Réessayez dans votre navigateur habituel.',
    save:'Envoi en cours…',
    unknown:'Envoi non confirmé. Vous pouvez réessayer avec la même adresse.',
    mail:'Demander une invitation par e-mail'
  }:{
    check:'Complete the security check below.',
    blocked:'The check could not load. Allow challenges.cloudflare.com or try another browser.',
    retry:'Restarting the security check…',
    verify:'The security check did not finish. Try again in your regular browser.',
    save:'Submitting your request…',
    unknown:'We couldn’t confirm your request. You can retry with the same address.',
    mail:'Request an invitation by email'
  };
  const check=$('#check');
  function problem(message){
    const link=document.createElement('a');
    link.href='mailto:hello@damdam.tel?subject='+encodeURIComponent(fr?'Accès anticipé à DamDam':'DamDam early access');
    link.textContent=messages.mail;
    status.replaceChildren(message+' ',link);
  }
  async function loadCheck(){
    if(window.turnstile?.render)return;
    const script=document.createElement('script');
    script.src='https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
    let timer;
    try {
      await new Promise((resolve,reject)=>{
        timer=setTimeout(reject,20000);
        script.onload=()=>window.turnstile?.render?resolve():reject();
        script.onerror=()=>reject();
        document.head.append(script);
      });
    } finally {
      clearTimeout(timer);
      script.onload=script.onerror=null;
      if(!window.turnstile?.render)script.remove();
    }
  }
  async function challenge(){
    for(let attempt=0;attempt<2;attempt++){
      let widget,timer;
      try{
        status.textContent=messages.check;
        const token=await new Promise((resolve,reject)=>{
          timer=setTimeout(()=>reject('timeout'),120000);
          widget=window.turnstile.render('#check',{
            sitekey:form.dataset.sitekey,action:'early_access',language:locale,
            size:'flexible',appearance:'always',retry:'never',
            callback:resolve,
            'error-callback':()=>{reject('retry');return true;},
            'expired-callback':()=>reject('retry'),
            'timeout-callback':()=>reject('timeout'),
            'before-interactive-callback':()=>check.scrollIntoView({block:'center'})
          });
        });
        if(!token)throw Error();
        return token;
      }catch(error){
        if(attempt||error!=='retry')throw Error();
      }finally{
        clearTimeout(timer);
        if(widget!=null)window.turnstile.remove(widget);
      }
      status.textContent=messages.retry;
      await new Promise(resolve=>setTimeout(resolve,1500));
    }
  }
  email.oninput=()=>{
    email.removeAttribute('aria-invalid');
    status.textContent='';
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    if(button.disabled)return;
    const address=email.value.trim();
    if(!email.validity.valid || !/^[^@\s]+@[^@\s]+\.[a-z]{2,63}$/i.test(address) || address.includes('..') || /^\.|\.@/.test(address) || address.split('@')[0].length>64){
      email.setAttribute('aria-invalid','true');
      status.dataset.state='error';
      status.textContent=form.dataset.invalid;
      email.focus();return;
    }
    status.dataset.state='working';
    form.setAttribute('aria-busy','true');
    status.textContent=form.dataset.wait;
    button.disabled=email.disabled=kind.disabled=true;
    let saved=false,timer,phase='blocked';
    try{
      await loadCheck();
      phase='verify';
      const token=await challenge();
      phase='unknown';
      status.textContent=messages.save;
      const controller=new AbortController();
      timer=setTimeout(()=>controller.abort(),20000);
      const response=await fetch('/early-access',{method:'POST',credentials:'omit',referrerPolicy:'no-referrer',
        headers:{'Content-Type':'application/json'},signal:controller.signal,redirect:'error',
        body:JSON.stringify({email:address,kind:kind.value,locale,website:$('#website').value,token})});
      saved=response.status===204;
      if(saved){
        status.textContent=form.dataset.success;
        form.reset();
        button.hidden=true;
      }else if(response.status===400)status.textContent=form.dataset.invalid;
      else if(response.status===429)status.textContent=form.dataset.limit;
      else problem(response.status===403?messages.verify:messages.unknown);
    }catch{problem(messages[phase]);}
    finally{
      clearTimeout(timer);
      form.removeAttribute('aria-busy');
      status.dataset.state=saved?'success':'error';
      if(!saved)button.disabled=email.disabled=kind.disabled=false;
      status.focus();
    }
  };
})();

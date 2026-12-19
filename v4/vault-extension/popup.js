'use strict';
const statusText=document.querySelector('p');
const buttons=[...document.querySelectorAll('button')];
const locked=state=>buttons.forEach(button=>button.disabled=state);

async function start(){
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
  const url=new URL(tab.url);
  if(url.protocol!=='https:'||url.username||url.password)throw Error();
  const site=url.origin;
  document.querySelector('#site').textContent=site;
  locked(false);
  for(const button of buttons)button.onclick=async()=>{
    locked(true);
    try{
      const vault=document.querySelector('#vault').value;
      if(!/^[A-Za-z0-9_-]{1,64}$/.test(vault))throw Error();
      statusText.textContent='Check native Vault approval, host registration and the HTTPS sign-in form.';
      const ok=await chrome.runtime.sendMessage({action:button.id,vault,site,tabId:tab.id});
      if(!ok)throw Error();
      statusText.textContent=button.id==='fill'?'Filled. Review before submitting.':'Saved in local Vault.';
    }catch{statusText.textContent='Request failed or cancelled. '+statusText.textContent;}
    finally{locked(false);}
  };
}
start().catch(()=>{statusText.textContent='Open a secure HTTPS website first.';});

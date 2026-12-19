'use strict';
// This function runs only on a user gesture, in the top frame's isolated world.
function signIn(expected,credentials){
  if(window!==top||location.origin!==expected||!isSecureContext)return false;
  const visible=el=>el instanceof HTMLInputElement&&!el.disabled&&!el.readOnly&&el.getClientRects().length&&
    getComputedStyle(el).visibility==='visible'&&getComputedStyle(el).opacity!=='0';
  const candidates=[...document.querySelectorAll('input[type=password]')].filter(visible);
  if(candidates.length!==1)return false;
  const password=candidates[0],form=password.form;
  if(!form||form.method.toLowerCase()!=='post'||new URL(form.action).origin!==expected||
     password.autocomplete.includes('new-password')||form.querySelector('[formaction]'))return false;
  const users=[...form.elements].filter(el=>visible(el)&&['email','text'].includes(el.type)&&
    (el.type==='email'||el.autocomplete.includes('username')||/login|user|email/i.test(el.name)));
  if(users.length!==1)return false;
  if(!credentials)return true;
  const user=users[0];
  if(user.value&&user.value!==credentials.account)return false;
  if(password.value)return false;
  const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
  set.call(user,credentials.account);
  set.call(password,credentials.value);
  for(const el of [user,password]){
    el.dispatchEvent(new Event('input',{bubbles:true}));
    el.dispatchEvent(new Event('change',{bubbles:true}));
  }
  return user.value===credentials.account&&password.value===credentials.value;
}

async function serve({action,vault,tabId,site}){
  if(!['save','fill'].includes(action)||!/^[A-Za-z0-9_-]{1,64}$/.test(vault))throw Error();
  const tab=await chrome.tabs.get(tabId);
  if(!tab.active||new URL(tab.url).origin!==site||!site.startsWith('https://'))throw Error();
  const inspect=async(documentId,credentials)=>{
    const target=documentId?{tabId:tab.id,documentIds:[documentId]}:{tabId:tab.id,frameIds:[0]};
    const [frame]=await chrome.scripting.executeScript({target,func:signIn,args:[site,credentials||null]});
    if(!frame?.result||!frame.documentId)throw Error();
    return frame.documentId;
  };
  const documentId=action==='fill'?await inspect():null;
  const reply=await chrome.runtime.sendNativeMessage('com.highhx.vault',{action,vault,site});
  if(!reply?.ok)throw Error();
  if(documentId){
    const current=await chrome.tabs.get(tabId);
    if(!current.active||new URL(current.url).origin!==site)throw Error();
    await inspect(documentId,{account:reply.account,value:reply.value});
  }
}
chrome.runtime.onMessage.addListener((request,sender,reply)=>{
  if(sender.url!==chrome.runtime.getURL('popup.html')||sender.id!==chrome.runtime.id)return false;
  const badge=async text=>{
    try{
      await chrome.action.setBadgeText({tabId:request.tabId,text});
      await chrome.action.setTitle({tabId:request.tabId,title:text==='!'?'Vault declined or form unavailable. Check host registration, unlock prompt and HTTPS sign-in form.':'Vault request completed.'});
    }catch{/* Tab closed. */}
  };
  serve(request).then(()=>{badge('OK');reply(true);},()=>{badge('!');reply(false);});
  return true;
});

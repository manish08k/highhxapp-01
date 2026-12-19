const join=document.querySelector('#join'),status=document.querySelector('#status'),leave=document.querySelector('#leave'),
  workspace=document.querySelector('#workspace');
const key='highhx-remote-room';
let identity;
try{identity=JSON.parse(sessionStorage.getItem(key)||'null');}catch{identity=null;}
async function collaborate(data){
  const response=await fetch('/room',{method:'POST',headers:{'Content-Type':'application/json','X-HIGHHX-Room':'1',
    ...(identity?.token?{Authorization:'Bearer '+identity.token}:{})},body:JSON.stringify(data),signal:AbortSignal.timeout(5500)});
  const result=await response.json();
  if(!response.ok)throw new Error(result.error||'Could not contact the room.');
  return result;
}
let client;
async function enter(){
  if(!identity)return;
  client?.pause();
  client=new SharedRoomClient(workspace,collaborate,identity.user);
  client.oninvite=code=>{client.element('code').textContent=location.origin+'/#'+code;};
  leave.textContent=identity.device?'Sign out session '+identity.device.slice(0,10):'Leave this browser session';
  leave.hidden=false;join.hidden=true;workspace.hidden=false;status.textContent='';
  await client.open(identity.room);
}
join.onsubmit=async event=>{
  event.preventDefault();
  try{
    identity=await collaborate({action:'join',...Object.fromEntries(new FormData(join))});
    sessionStorage.setItem(key,JSON.stringify(identity));history.replaceState(null,'',location.pathname);
    join.reset();await enter();
  }catch(error){status.textContent=error.message;}
};
leave.onclick=()=>{
  if(client?.pending&&!confirm('Leave this browser session? Export the unsent draft first if you need to keep it.'))return;
  client?.pause();
  if(identity)collaborate({action:"logout",room:identity.room}).catch(()=>{status.textContent="Signed out locally. Server sign-out could not be confirmed.";});
  sessionStorage.removeItem(key);
  if(client?.pending)RoomUI.storage(client.key(),null);
  identity=null;workspace.replaceChildren();join.hidden=false;workspace.hidden=true;leave.hidden=true;
};
if(/^#[A-Za-z0-9_-]{40,60}$/.test(location.hash))join.elements.invitation.value=location.hash.slice(1);
if(identity)enter().catch(error=>{status.textContent=error.message;});

if(!document.documentElement.hasAttribute('data-no-passkeys')&&window.PublicKeyCredential?.parseCreationOptionsFromJSON&&window.PublicKeyCredential?.parseRequestOptionsFromJSON){
  const register=RoomUI.button('Register passkey',()=>authenticate(true));
  const signin=RoomUI.button('Sign in with passkey',()=>authenticate(false));
  join.after(signin,register);
  const syncButtons=()=>{register.hidden=!identity||!!identity.authMethod;signin.hidden=!!identity;};
  new MutationObserver(syncButtons).observe(join,{attributes:true,attributeFilter:['hidden']});
  syncButtons();
  async function authenticate(enroll){
    signin.disabled=register.disabled=true;
    try{
      const prefix=enroll?'register':'passkey';
      const room=identity?.room;
      const {handle,options}=await collaborate({action:prefix+'_begin',room});
      const credential=enroll?
        await navigator.credentials.create({publicKey:PublicKeyCredential.parseCreationOptionsFromJSON(options)}):
        await navigator.credentials.get({publicKey:PublicKeyCredential.parseRequestOptionsFromJSON(options)});
      const result=await collaborate({action:prefix+'_finish',handle,room,credential:credential.toJSON()});
      if(enroll){status.textContent='Passkey registered for this membership.';register.hidden=true;}
      else{
        identity=result;sessionStorage.setItem(key,JSON.stringify(identity));history.replaceState(null,'',location.pathname);
        await enter();
      }
    }catch(error){status.textContent=error.message;}
    finally{signin.disabled=register.disabled=false;}
  }
}

if(document.documentElement.hasAttribute('data-oidc')){
  const stateKey='highhx-oidc';
  const button=RoomUI.button('Organization sign-in',async()=>{
    try{
      const {url,state,binding}=await collaborate({action:'oidc_begin'});
      sessionStorage.setItem(stateKey,JSON.stringify({state,binding}));
      location.assign(url);
    }catch(error){status.textContent=error.message;}
  });
  join.after(button);button.hidden=join.hidden;
  new MutationObserver(()=>{button.hidden=join.hidden;}).observe(join,{attributes:true,attributeFilter:['hidden']});
  const params=new URLSearchParams(location.search);
  if(params.has('state')){
    history.replaceState(null,'',location.pathname);
    const saved=JSON.parse(sessionStorage.getItem(stateKey)||'{}');
    sessionStorage.removeItem(stateKey);
    if(saved.state===params.get('state')&&params.has('code')){
      collaborate({action:'oidc_finish',...saved,code:params.get('code')}).then(async result=>{
        identity=result;sessionStorage.setItem(key,JSON.stringify(identity));await enter();
      }).catch(error=>status.textContent=error.message);
    }else status.textContent='Sign-in cancelled or expired.';
  }
}

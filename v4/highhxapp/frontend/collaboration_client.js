const RoomUI={
  node(tag,text){const out=document.createElement(tag);if(text!==undefined)out.textContent=text;return out;},
  button(label,run){const button=this.node('button',label);button.type='button';button.className='btn sm';button.onclick=run;return button;},
  storage(key,value){
    if(arguments.length===1){try{return JSON.parse(localStorage.getItem(key)||'null');}catch{return null;}}
    if(value===null)localStorage.removeItem(key);else localStorage.setItem(key,JSON.stringify(value));
  },
  download(content,name='shared-note.md',type='text/markdown'){
    const url=URL.createObjectURL(new Blob([content],{type})),anchor=this.node('a');
    anchor.href=url;anchor.download=name;anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
};

class SharedRoomClient {
  constructor(container,send,namespace='owner'){
    this.container=container;this.send=send;this.namespace=namespace;this.room=null;this.head=null;
    this.timer=null;this.pending=null;this.busy=false;this.closed=false;this.revisionText='';this.stalled=false;
    this.membersKey='';this.role='';
    container.innerHTML=`
      <h2 data-room-title></h2><p data-room-role></p>
      <div class="room-actions"><label>Search channels <input type="search" maxlength="100" data-room-search></label><label>Workspace documents <select data-room-documents></select></label>
      <button type="button" data-room-new-document hidden>New shared note</button></div><p data-room-status role="status"></p>
      <section data-room-conversation></section>
      <label>Shared Markdown <textarea data-room-text rows="14" spellcheck="false" readonly></textarea></label>
      <div class="room-actions"><button type="button" data-room-retry>Reconnect / retry</button>
        <button type="button" data-room-download>Export current Markdown</button></div>
      <details data-room-history hidden></details>
      <details data-room-deliverables hidden open><summary>Shared files</summary><div data-room-files></div></details>
      <details open><summary>Presence and cursors</summary><ul data-room-presence></ul></details>
      <details><summary>Comments</summary><label>Comment <textarea data-room-comment rows="3"></textarea></label>
        <button type="button" data-room-add-comment>Add comment at cursor</button><div data-room-comments></div></details>
      <details><summary>Review and approval history</summary><label>Review details <textarea data-room-review rows="2"></textarea></label>
        <div data-room-decisions class="room-actions"></div><div data-room-reviews></div></details>
      <details><summary>Activity</summary><ul data-room-activity></ul></details>
      <details data-room-management hidden><summary>Manage room access</summary>
        <label>Invitation role <select data-room-invite-role></select></label>
        <label>Access scope <select data-room-invite-scope><option value="room">This room</option><option value="workspace">Workspace documents</option></select></label><label>Optional meeting password <input type="password" autocomplete="new-password" minlength="10" maxlength="128" data-room-invite-password></label><label>Expires in hours <input data-room-hours type="number" min="1" max="24" value="24"></label>
        <label>Uses <input data-room-uses type="number" min="1" max="30" value="1"></label>
        <p>Invites include room history and files before call admission. Group links require a room viewer or commenter. Group memberships expire with the link. Single-use memberships follow workspace policy.</p>
        <section data-room-external hidden>
          <label>External partner domain (optional) <input data-room-partner maxlength="60"></label>
          <p>Owner label only, no domain verification. Partner access includes room history and files.
          Use a room-only viewer or commenter. Access expires with the invitation.</p>
          <div data-room-partners></div>
        </section>
        <button type="button" data-room-invite>Create invitation</button>
        <output data-room-code></output><p data-room-alias></p><button type="button" hidden data-room-copy>Copy invitation</button><div data-room-members></div></details>`;
    this.editor=this.element('text');
    this.editor.oninput=()=>this.changed();
    this.element('retry').onclick=()=>{this.stalled=false;this.schedule(0);};
    this.element('download').onclick=()=>RoomUI.download(this.editor.value);
    this.element('documents').onchange=async()=>{
      const select=this.element('documents');
      if(this.pending&&!confirm('Switch documents? The unsent draft stays on this device.')){select.value=this.room;return;}
      await this.open(select.value);
    };
    this.element('new-document').onclick=async()=>{
      const title=prompt('Name this shared note','');
      if(!title?.trim())return;
      try{
        const created=await this.request('new_document',{title:title.trim()});
        await this.open(created.id);
      }catch(error){this.status(error.message);}
    };
    this.element('add-comment').onclick=()=>this.mutate('comment',{body:this.element('comment').value,position:this.editor.selectionStart},'comment');
  }
  element(name){return this.container.querySelector('[data-room-'+name+']');}
  status(value){this.element('status').textContent=value;}
  key(){return 'highhx-room-draft:'+this.namespace+':'+this.room;}
  request(action,data={}){return this.send({action,room:this.room,...data});}
  async open(id){
    this.element('code').textContent='';
    this.element('alias').textContent='';
    this.element('copy').hidden=true;
    this.element('invite-password').value='';
    this.element('uses').value=1;
    this.element('hours').value=24;
    this.pause();this.closed=false;this.room=id;this.head=null;this.pending=RoomUI.storage(this.key());
    this.revisionText='';this.role='';this.editor.value=this.pending?.markdown||'';this.editor.readOnly=true;this.stalled=false;
    this.documentPanel();
    this.conversation=new RoomConversation(this);
    await this.tick();
  }
  pause(){
    this.conversation?.close();this.closed=true;clearTimeout(this.timer);
  }
  schedule(delay){
    clearTimeout(this.timer);
    if(!this.closed)this.timer=setTimeout(()=>this.tick(),delay);
  }
  changed(){
    if(!this.room||this.head==null)return;
    if(this.editor.value===this.revisionText&&!this.pending)return;
    // Keep the base passed to the first edit while this draft accumulates offline changes.
    const previous=this.pending;
    this.pending={key:!previous||previous.submitted?crypto.randomUUID():previous.key,base:previous?.base??this.head,
      markdown:this.editor.value};
    try{RoomUI.storage(this.key(),this.pending);}
    catch{this.status('Offline storage is full. Export your draft before closing this room.');}
    if(!this.stalled)this.schedule(550);
  }
  async tick(){
    if(this.busy||this.closed)return;
    this.busy=true;
    const room=this.room;
    let retry=1400;
    try{
      if(this.pending&&!this.stalled){
        if(!this.role){
          const state=await this.request('state');
          if(this.room!==room||this.closed)return;
          this.render(state,true);
        }
        if(!this.canEdit()){
          this.stalled=true;this.status('Editing is restricted. Download your retained draft or retry after access is restored.');
        }else{
          this.pending.submitted=true;
          try{RoomUI.storage(this.key(),this.pending);}catch{}
          const outgoing=this.pending;
          this.editor.readOnly=true;
          const reply=await this.request('edit',outgoing);
          if(this.room!==room||this.closed)return;
          this.pending=null;RoomUI.storage(this.key(),null);this.render(reply);
        }
      }else{
        const result=await this.request('state',{after:this.head,cursor:this.editor.selectionStart,selection:this.editor.selectionEnd});
        if(this.room!==room||this.closed)return;
        this.render(result,Boolean(this.pending));
      }
      if(!this.stalled)this.status(`Connected · revision ${this.head}`);
    }catch(error){
      if(this.room!==room||this.closed)return;
      retry=3000;
      if(this.pending&&(/expired|cannot edit|storage limit/.test(error.message))){
        this.stalled=true;
        this.status(error.message+' Export your retained draft before replacing it.');
      }else this.status(error.message+(this.pending?' · local draft retained.':' · reconnecting.'));
    }finally{
      this.busy=false;
      if(this.room===room&&!this.closed){
        this.editor.readOnly=!this.canEdit();
        this.schedule(retry);
      }else if(!this.closed)this.schedule(0);
    }
  }
  documentPanel(){
    const panel=this.element('history'),access=RoomUI.node('select'),versions=RoomUI.node('select');
    const output=RoomUI.node('pre'),status=RoomUI.node('output');
    const room=this.room,send=(action,data={})=>this.send({action,room,...data});
    let current,preview,busy=false;
    const run=async fn=>{
      if(busy)return;
      busy=true;status.textContent='Loading…';
      try{status.textContent=await fn();}
      catch(error){status.textContent=error.message;}
      finally{busy=false;}
    };
    const load=()=>run(async()=>{
      preview=null;output.textContent='';current=this.documentAccess;access.value=current;
      const items=await send('document_versions');
      versions.replaceChildren(...items.map(row=>new Option('Revision '+row.number+(row.author?' · '+row.author+' · '+new Date(row.changed*1000).toLocaleString():''),row.number)));
      return items.length+' retained revisions';
    });
    for(const value of ['owner','admin','editor'])access.add(new Option(value+' or higher',value));
    access.setAttribute('aria-label','Minimum edit role');versions.setAttribute('aria-label','Saved revision');
    versions.onchange=()=>{preview=null;output.textContent='';};
    panel.open=false;panel.hidden=true;
    panel.replaceChildren(RoomUI.node('summary','Document access and history'),
      RoomUI.node('p','Editing permissions apply only to shared Markdown. The owner can inspect up to 97 retained revisions.'),access,
      RoomUI.button('Apply edit policy',()=>run(async()=>{
        const value=await send('document_policy',{minimum:access.value,previous:current});
        current=value.minimum;return 'Policy saved.';
      })),versions,RoomUI.button('Refresh',load),
      RoomUI.button('Preview revision',()=>run(async()=>{
        const revision=Number(versions.value),value=await send('document_view',{revision});
        if(revision!==Number(versions.value))return 'Selection changed. Preview again.';
        preview={revision,head:value.head};output.textContent=value.markdown;
        return 'Previewing revision '+revision;
      })),RoomUI.button('Restore revision',()=>run(async()=>{
        if(!preview||this.pending||this.room!==room)throw Error('Wait for edits to sync and preview a revision first.');
        if(!confirm('Restore this revision for all members?'))return 'Cancelled';
        const result=await send('document_restore',preview);
        preview=null;this.schedule(0);
        return 'Restored at revision '+result.head;
      })),status,output);
    panel.ontoggle=()=>{if(panel.open)load();};
  }
  canEdit(){
    return this.role==='owner'||(this.role==='admin'&&this.documentAccess!=='owner')||
      (this.role==='editor'&&this.documentAccess==='editor');
  }
  render(state,keepDraft=false){
    this.documentAccess=state.documentAccess||'editor';
    this.element('history').hidden=state.role!=='owner';
    this.head=state.head;this.role=state.role;this.cohost=!!state.cohost;this.actor=state.user;
    this.conversation.describe(state);
    this.conversation?.showSeat(state.seat);
    if(this.documentSpace!==state.space||this.documentRoom!==this.room||this.category!==state.category){
      this.category=state.category;
      this.documentSpace=state.space;this.documentRoom=this.room;
      const requested=this.room;
      this.request('channels').then(items=>{
        if(requested!==this.room||this.closed)return;
        const picker=this.element('documents');
        const search=this.element('search');
        const filter=()=>{
          const term=search.value.trim().toLowerCase();
          const rows=items.filter(item=>item.id===this.room||(item.category+' '+item.title).toLowerCase().includes(term));
          picker.replaceChildren(...rows.map(item=>new Option((item.category?item.category+' / ':'')+(item.private_channel?'Private · ':'')+(item.announcements?'Announcements · ':'')+item.title,item.id)));
          picker.value=this.room;
        };
        search.oninput=filter;filter();
      }).catch(error=>this.status(error.message));
    }
    this.element('new-document').hidden=state.scope!=='workspace'||!['owner','admin'].includes(state.role);
    this.element('title').textContent=state.title;this.element('role').textContent='Role: '+state.role;
    if(typeof state.markdown==='string'&&!keepDraft){
      const same=this.editor.value===state.markdown;
      this.revisionText=state.markdown;
      if(!same){
        const cursor=this.editor.selectionStart,selection=this.editor.selectionEnd;
        this.editor.value=state.markdown;
        this.editor.setSelectionRange(Math.min(cursor,state.markdown.length),Math.min(selection,state.markdown.length));
      }
    }
    const files=state.files||[], fileKey=JSON.stringify(files);
    this.element('deliverables').hidden=!files.length;
    if(fileKey!==this.fileKey){
      this.fileKey=fileKey;
      this.element('files').replaceChildren(...files.map(file=>RoomUI.button(file.name,async()=>{
        try{
          const result=await this.request('download_file',{file:file.id});
          const bytes=Uint8Array.from(atob(result.data),character=>character.charCodeAt(0));
          const url=URL.createObjectURL(new Blob([bytes],{type:'application/octet-stream'}));
          const link=RoomUI.node('a');link.href=url;link.download=result.name;link.click();
          setTimeout(()=>URL.revokeObjectURL(url),1000);
        }catch(error){this.status(error.message);}
      })));
    }
    this.element('presence').replaceChildren(...state.presence.filter(person=>person.id!==state.user).map(person=>{
      const item=RoomUI.node('li');
      const cursor=RoomUI.button(`${person.name} · ${person.role} · position ${person.cursor+1}`,()=>{
        this.editor.setSelectionRange(person.cursor,person.selection);this.editor.focus();
      });
      item.append(cursor);return item;
    }));
    if(!this.element('presence').children.length)this.element('presence').append(RoomUI.node('li','No other active members.'));
    this.element('comments').replaceChildren(...state.comments.map(note=>{
      const card=RoomUI.node('article');
      card.append(RoomUI.button(note.actor+' · position '+(note.position+1),()=>{
        this.editor.setSelectionRange(note.position,note.position);this.editor.focus();
      }),RoomUI.node('p',note.body));
      return card;
    }));
    this.element('reviews').replaceChildren(...state.reviews.map(review=>{
      const card=RoomUI.node('article');
      card.append(RoomUI.node('strong',`${review.actor} · ${review.decision} · revision ${review.revision}`),RoomUI.node('p',review.body));
      return card;
    }));
    this.element('activity').replaceChildren(...state.activity.map(log=>
      RoomUI.node('li',`${new Date(log.time*1000).toLocaleString()} · ${log.actor} · ${log.action}`)));
    this.element('add-comment').disabled=!['owner','admin','editor','commenter'].includes(state.role);
    const admins=['owner','admin'].includes(state.role);
    this.element('management').hidden=!admins;
    const keys=JSON.stringify([state.role,state.members,state.partners]);
    if(keys!==this.membersKey){
      this.membersKey=keys;
      this.element('decisions').replaceChildren();
      for(const [decision,label] of [['requested','Request review'],['approved','Approve revision'],['changes requested','Request changes']]){
        if(decision==='requested'?this.canEdit():admins)this.element('decisions').append(RoomUI.button(label,()=>this.mutate('review',{
          decision,body:this.element('review').value,base:this.head
        },'review')));
      }
      if(admins)this.management(state.members,state.privateChannel?"room":state.scope,state.partners);
    }
    this.onstate?.(state);
  }
  management(members,scope,partners=[]){
    this.element('external').hidden=this.role!=='owner';
    const directory=this.element('partners');directory.replaceChildren();
    for(const {partner,active,pending} of partners){
      const row=RoomUI.node('p',partner+' · '+active+' members · '+pending+' invitations ');
      row.append(RoomUI.button('Disconnect partner',()=>{
        if(confirm('Revoke all memberships and invitations for '+partner+' in this room?'))
          this.mutate('partner_disconnect',{partner});
      }));
      directory.append(row);
    }
    const options=['editor','commenter','viewer',...(this.role==='owner'?['admin']:[])];
    const inviteRole=this.element('invite-role');inviteRole.replaceChildren(...options.map(role=>new Option(role,role)));
    const inviteScope=this.element('invite-scope');
    inviteScope.options[1].disabled=scope!=='workspace';
    if(scope!=='workspace')inviteScope.value='room';
    this.element('uses').disabled=this.role!=='owner';
    this.element('invite').onclick=async()=>{
      try{
        const field=this.element('invite-password');
        const room=this.room,uses=this.element('uses').valueAsNumber,hours=this.element('hours').valueAsNumber;
        const result=await this.request('invite',{uses,hours,partner:this.role==='owner'?this.element('partner').value.trim():'',role:inviteRole.value,scope:inviteScope.value,password:field.value});
        if(room!==this.room||this.closed)return;
        field.value='';this.element('partner').value='';
        this.element('alias').textContent='Meeting code '+result.meetingCode+' · Code and link share '+uses+' use(s) and expire in '+hours+' hour(s). Send any password separately.';
        const copy=this.element('copy');
        copy.hidden=!navigator.clipboard?.writeText;
        copy.onclick=async()=>{
          try{await navigator.clipboard.writeText(this.element('code').textContent);this.status('Invitation copied');}
          catch{this.status('Clipboard unavailable. Select the invitation text to copy it.');}
        };
        this.oninvite?.(result.invitation);
      }catch(error){this.status(error.message);}
    };
    this.element('members').replaceChildren();
    for(const member of members){
      const row=RoomUI.node('div');
      row.append(RoomUI.node('span',member.name+' · '+member.role+' '));
      if(member.role!=='admin'||this.role==='owner'){
        const picker=RoomUI.node('select');picker.setAttribute('aria-label','Role for '+member.name);
        picker.add(new Option('Select access change',''));
        for(const role of member.partner?['viewer','commenter','revoke']:[...options,'revoke'])picker.add(new Option(role,role));
        row.append(picker,RoomUI.button('Apply',()=>{
          if(!picker.value||picker.value==='revoke'&&!confirm('Revoke access for '+member.name+'?'))return;
          this.mutate('member',{user:member.id,role:picker.value});
        }));
      }
      this.element('members').append(row);
    }
  }
  async mutate(action,data,clear){
    try{
      await this.request(action,data);
      if(clear)this.element(clear).value='';
      this.schedule(0);
    }catch(error){this.status(error.message);}
  }
}

class RoomConversation {
  constructor(client){
    this.client=client;
    const room=client.room;
    this.request=(action,data={})=>client.send({action,...data,room});
    this.root=client.element('conversation');
    this.root.innerHTML=`<h3>HIGHHX Meet</h3><p data-network>Room administrators can see attendance. Direct calls share your network address with room participants. Up to four devices.</p>
      <div class="room-actions" data-controls></div><div data-video></div><output data-call></output>
      <h3>HIGHHX Connect</h3><div class="room-actions" data-huddle></div><p data-description></p><details data-policy hidden><summary>Room policies</summary>

      <label>Chat retention in days (0 keeps all) <input type="number" data-days min="0" max="36500"></label>
      <label><input type="checkbox" data-hold> Preserve messages and disable editing and deletion</label>
      <label><input type="checkbox" data-announcements> Administrators post announcements only</label>
      <label>Seconds between guest posts <input type="number" min="0" max="3600" data-slow_seconds></label>
      <label>Repeated text cooldown in seconds <input type="number" min="0" max="3600" data-repeat_seconds></label>
      <p>Zero disables a cooldown. Administrators and the owner are exempt. Scheduled posts are deferred.</p>
      <label>Direct call recording requests <select data-record-mode><option value="off">Disabled</option><option value="owner">Owner only</option><option value="hosts">Owner and administrators</option></select></label>
      <label><input type="checkbox" data-delegate_hosts> Let room admins co-host (admit guests and disconnect non-admins)</label><label><input type="checkbox" data-locked> Lock meeting to new guests</label><label><input type="checkbox" data-waiting> Require admission before joining the call</label><label><input type="checkbox" data-restrict_share> Limit screen sharing to owners and administrators. Direct calls enforce this in the app only. LiveKit restricts declared track sources and affected presenters must rejoin.</label><label hidden><input type="checkbox" data-webinar> LiveKit webinar · only owners and administrators present</label></details>
      <small>Filters · has:file · file:name · has:poll · is:saved · is:pinned · from:me · after:YYYY-MM-DD · before:YYYY-MM-DD</small><label>Search messages <input type="search" maxlength="200"></label>
      <div data-feed role="log"></div><div data-pages></div><div data-actions></div>
      <output role="status"></output>`;
    const get=q=>this.root.querySelector(q);
    this.controls=get('[data-controls]');this.video=get('[data-video]');this.callStatus=get('[data-call]');
    this.huddleState=RoomUI.node('span');
    get('[data-huddle]').append(this.huddleState,
      this.button('Audio huddle',()=>this.huddle(false)),
      this.button('Video huddle',()=>this.huddle(true)),
      this.button('Shared document',()=>{client.editor.scrollIntoView({block:'center'});client.editor.focus();}));
    this.description=get('[data-description]');
    this.editDescription=this.button('Edit channel description',async()=>{
      const version=this.descriptionVersion;
      const description=prompt('Channel description · up to 500 characters. Clear to remove.',this.description.textContent);
      if(description===null||this.closed)return;
      this.describe(await this.request('describe_channel',{description,version}));
    });
    this.editDescription.hidden=true;
    this.description.after(this.editDescription);
    this.groupLabel=RoomUI.node('p');
    this.groupLabel.setAttribute('role','status');this.controls.before(this.groupLabel);
    this.feed=get('[data-feed]');this.status=this.root.lastElementChild;this.search=get('[type=search]');
    this.search.oninput=()=>{this.before=null;this.refresh();};
    this.typing=RoomUI.node('output');this.feed.before(this.typing);
    this.pages=get('[data-pages]');
    this.actions=get('[data-actions]');
    if(client.namespace!=='owner'){this.sharedBoards();this.sharedRecordings();}
    this.resume=event=>{
      if(this.closed||document.hidden)return;
      if(event.type==='storage'){
        if(event.key!==this.key)return;
        this.queue=RoomUI.storage(this.key)||[];
        if(this.queueCount)this.queueCount.textContent=this.queue.length?this.queue.length+' pending':'';
      }else{
        this.retryAfter=0;
        this.client.schedule(0);
      }
      this.refresh();
    };
    for(const event of ['online','pageshow','storage'])window.addEventListener(event,this.resume);
    document.addEventListener('visibilitychange',this.resume);
    this.resourcesPanel();this.searchTools();this.whiteboard();this.sharedCanvas();
    this.audiencePanel();
    this.idle();
    this.refresh();
  }
  describe(state){
    if(this.closed||state.descriptionVersion<this.descriptionVersion)return;
    this.descriptionVersion=state.descriptionVersion;
    this.description.textContent=state.description||'';
    this.description.hidden=!state.description;
    this.editDescription.hidden=!['admin','owner'].includes(this.client.role);
  }
  sharedCanvas(){
    const box=RoomUI.node('details'),stage=RoomUI.node('div'),tools=RoomUI.node('div'),status=RoomUI.node('output');
    const text=RoomUI.node('textarea'),source=RoomUI.node('select'),target=RoomUI.node('select'),x=RoomUI.node('input'),y=RoomUI.node('input');
    text.maxLength=4000;text.placeholder='Card text';
    for(const field of [x,y]){field.type='number';field.min=-30000;field.max=30000;field.value='0';}
    for(const [field,title] of [[source,'Selected card'],[target,'Connect to'],[text,'Card text'],[x,'X'],[y,'Y']]){
      const label=RoomUI.node('label',title);label.append(field);tools.append(label);
    }
    const svg=tag=>document.createElementNS('http://www.w3.org/2000/svg',tag);
    let revision,doc,edit=false,busy=false,timer,editing=false;
    const select=()=>{
      const node=doc?.nodes.find(n=>n.id===source.value);
      text.value=node?.text||'';x.value=node?.x??0;y.value=node?.y??0;editing=false;
    };
    const draw=()=>{
      const selected=source.value,destination=target.value;
      source.replaceChildren(new Option('New card',''));target.replaceChildren(new Option('Choose card',''));
      const map=new Map(doc.nodes.map(n=>[n.id,n]));
      const left=Math.min(0,...doc.nodes.map(n=>n.x))-20,top=Math.min(0,...doc.nodes.map(n=>n.y))-20;
      const width=Math.max(580,...doc.nodes.map(n=>n.x+n.width))-left+20;
      const height=Math.max(230,...doc.nodes.map(n=>n.y+n.height))-top+20;
      const plane=RoomUI.node('div'),lines=svg('svg');
      Object.assign(plane.style,{position:'relative',width:width+'px',height:height+'px'});
      lines.setAttribute('width',width);lines.setAttribute('height',height);
      plane.append(lines);
      for(const edge of doc.edges){
        const a=map.get(edge.fromNode),b=map.get(edge.toNode),line=svg('line');
        for(const [key,value] of Object.entries({x1:a.x-left+a.width/2,y1:a.y-top+a.height/2,
            x2:b.x-left+b.width/2,y2:b.y-top+b.height/2,stroke:'currentColor','stroke-width':2}))line.setAttribute(key,value);
        lines.append(line);
      }
      doc.nodes.forEach((node,i)=>{
        const title=(i+1)+' · '+node.text.slice(0,48);
        for(const field of [source,target])field.add(new Option(title,node.id));
        const card=RoomUI.button(node.text,()=>{
          if(editing&&!confirm('Discard pending field edits?'))return;
          source.value=node.id;select();
        });
        Object.assign(card.style,{position:'absolute',left:(node.x-left)+'px',top:(node.y-top)+'px',
          width:node.width+'px',height:node.height+'px',whiteSpace:'pre-wrap',overflow:'auto',overflowWrap:'anywhere'});
        plane.append(card);
      });
      stage.replaceChildren(plane);
      if(map.has(selected))source.value=selected;
      if(map.has(destination))target.value=destination;
      if(!editing)select();
      if(!source.value&&!editing){x.value=doc.nodes.length%3*250;y.value=Math.floor(doc.nodes.length/3)*150;}
    };
    for(const input of [x,y,text])input.oninput=()=>{editing=true;};
    source.onchange=select;
    const save=async change=>{
      if(busy||!doc||!edit)throw Error('Wait for an editable canvas.');
      const next=structuredClone(doc);
      change(next);
      busy=true;
      try{
        const answer=await this.request('canvas_save',{document:next,revision});
        revision=answer.revision;doc=next;editing=false;draw();status.textContent='Shared changes saved.';
      }catch(error){status.textContent=error.message;throw error;}
      finally{busy=false;}
    };
    const write=this.button('Save card',()=>save(next=>{
      if(!text.value.trim())throw Error('Enter card text.');
      if(![x,y].every(f=>f.value!==''&&f.checkValidity()))throw Error('Enter coordinates from −30000 to 30000.');
      let node=next.nodes.find(n=>n.id===source.value);
      if(!node){
        node={id:crypto.randomUUID(),type:'text',width:220,height:120};next.nodes.push(node);
      }
      Object.assign(node,{text:text.value,x:x.valueAsNumber,y:y.valueAsNumber});
    }));
    const remove=this.button('Delete card',()=>{
      if(!source.value)throw Error('Choose an existing card.');
      if(confirm('Delete this card and its connections for everyone?'))return save(next=>{
        next.nodes=next.nodes.filter(n=>n.id!==source.value);
        next.edges=next.edges.filter(e=>e.fromNode!==source.value&&e.toNode!==source.value);
      });
    });
    const connect=this.button('Toggle connection',()=>save(next=>{
      const a=source.value,b=target.value;
      if(!a||!b||a===b)throw Error('Choose two different cards.');
      const i=next.edges.findIndex(e=>[a,b].includes(e.fromNode)&&[a,b].includes(e.toNode));
      if(i>=0)next.edges.splice(i,1);
      else next.edges.push({id:crypto.randomUUID(),fromNode:a,toNode:b});
    }));
    tools.append(write,remove,connect);
    tools.hidden=true;
    const poll=async()=>{
      clearTimeout(timer);
      if(this.closed||!box.open)return;
      try{
        if(busy)return;
        const before=revision;
        const state=await this.request('canvas_state',{revision});
        if(this.closed||busy||before!==revision)return;
        edit=state.edit;tools.hidden=false;
        for(const control of [text,x,y,write,remove,connect])control.disabled=!edit;
        if(state.document){
          if(editing){status.textContent='Another editor saved changes. Copy your edits before reloading.';return;}
          doc=state.document;revision=state.revision;draw();
        }
        if(!editing)status.textContent=doc.nodes.length+' cards · '+doc.edges.length+' connections'+(edit?'':' · read only');
      }catch(error){status.textContent=error.message;}
      finally{clearTimeout(timer);if(!this.closed&&box.open)timer=setTimeout(poll,3000);}
    };
    Object.assign(stage.style,{overflow:'auto',maxHeight:'50vh'});
    box.append(RoomUI.node('summary','Shared knowledge canvas'),RoomUI.node('p','Text cards and connectors are visible to all room members.'),tools,status,stage,
      this.button('Reload canvas',()=>{if(!editing||confirm('Discard pending edits?')){editing=false;revision=undefined;return poll();}}),
      this.button('Download JSON Canvas',()=>{
        if(!doc)throw Error('Wait for the board to load.');
        RoomUI.download(JSON.stringify(doc,null,2),'room.canvas','application/json');
      }));
    if(this.client.namespace==='owner'&&typeof api==='function')box.append(this.button('Save copy to Knowledge',async()=>{
      if(!doc)throw Error('Wait for the board to load.');
      const title=prompt('Local canvas title');
      if(title?.trim()){
        const result=await api('/api/canvas',{action:'create',title,document:doc});
        status.textContent='Saved '+result.name;
      }
    }));
    box.ontoggle=poll;this.callStatus.after(box);
  }
  whiteboard(){
    const box=RoomUI.node('details'),tools=RoomUI.node('div'),canvas=RoomUI.node('canvas');
    const status=RoomUI.node('output'),tool=RoomUI.node('select'),color=RoomUI.node('input');
    const width=RoomUI.node('input'),text=RoomUI.node('input'),transcript=RoomUI.node('details');
    const labels=RoomUI.node('section'),moderation=RoomUI.node('div');
    canvas.width=1280;canvas.height=720;
    canvas.style.cssText='display:block;width:100%;max-width:1280px;background:white;touch-action:none;border:1px solid #999';
    canvas.setAttribute('aria-label','Room whiteboard. Draw with pointer or use the text tool and Add text button.');
    const ctx=canvas.getContext('2d');
    const surface=RoomUI.node('canvas');surface.width=1280;surface.height=720;
    const base=surface.getContext('2d');
    const rows=new Map();
    let epoch=null,active=null,ids=[],timer,loading=false,again=false,editable=false,host=false,hold=false,ready=false;
    let tail=Promise.resolve(),pending=0;
    const paint=(target,shape)=>{
      const {tool,points,color,width,text}=shape;
      const [x,y]=points[0],[x2,y2]=points.at(-1);
      target.strokeStyle=target.fillStyle=color;target.lineWidth=width;
      target.lineJoin=target.lineCap='round';target.beginPath();
      if(tool==='text'){
        target.font=(16+width*2)+'px sans-serif';target.textBaseline='top';
        target.fillText(text,x,y,Math.max(1,1280-x));return;
      }
      if(tool==='rectangle')target.rect(x,y,x2-x,y2-y);
      else if(tool==='ellipse')target.ellipse((x+x2)/2,(y+y2)/2,Math.abs(x2-x)/2,Math.abs(y2-y)/2,0,0,Math.PI*2);
      else if(points.length===1){target.arc(x,y,width/2,0,Math.PI*2);target.fill();return;}
      else{target.moveTo(x,y);for(const [a,b] of points)target.lineTo(a,b);}
      target.stroke();
    };
    const redraw=()=>{
      ctx.drawImage(surface,0,0);
      if(active)paint(ctx,active);
    };
    const render=()=>{
      base.fillStyle='#fff';base.fillRect(0,0,1280,720);labels.replaceChildren();
      for(const id of ids){
        const row=rows.get(id);if(!row)continue;
        paint(base,row.shape);
        if(row.shape.tool==='text'||host){
          const line=RoomUI.node('p','#'+id+' · '+(row.shape.text||row.shape.tool));
          if(host&&!hold)line.append(this.button('Remove #'+id,()=>change('board_remove',{id})));
          labels.append(line);
        }
      }
      redraw();
    };
    const refresh=async()=>{
      clearTimeout(timer);
      if(!box.open||this.closed)return;
      if(loading){again=true;return;}
      loading=true;
      try{
        const data=await this.request('board_state',{known:Array.from(rows.keys())});
        if(this.closed||!box.open)return;
        const changed=epoch!==data.epoch||data.added.length||host!==data.admin||hold!==data.hold||ids.length!==data.ids.length;
        if(epoch!==data.epoch){active=null;rows.clear();}
        epoch=data.epoch;ids=data.ids;host=data.admin;hold=data.hold;
        const visible=new Set(ids);
        for(const key of rows.keys())if(!visible.has(key))rows.delete(key);
        for(const row of data.added)rows.set(row.id,row);
        ready=rows.size===ids.length;editable=data.edit&&ready;
        tools.hidden=!editable;moderation.hidden=!host||hold||!ready;undo.hidden=hold;
        canvas.style.touchAction=editable?'none':'auto';
        canvas.style.cursor=editable?'crosshair':'default';
        if(changed)render();
        if(!ready)again=true;
        status.textContent=rows.size+' of '+ids.length+' objects'+(hold?' · deletion frozen':'')+
          (editable?' · editing enabled':' · read only')+(pending?' · '+pending+' pending':'');
      }catch(error){ready=editable=false;tools.hidden=moderation.hidden=true;status.textContent=error.message;}
      finally{
        loading=false;
        if(!this.closed&&box.open)timer=setTimeout(refresh,again?0:1400);
        again=false;
      }
    };
    const failures=RoomUI.node('section');
    const change=(op,fields,baseEpoch=epoch)=>{
      pending++;
      tail=tail.then(async()=>{
        if(this.closed)return;
        try{
          await this.request(op,{epoch:baseEpoch,...fields});await refresh();
        }catch(error){
          const entry=RoomUI.node('p',error.message);
          entry.append(this.button('Retry',()=>{entry.remove();return change(op,fields,baseEpoch);}),
            this.button('Dismiss',()=>entry.remove()));
          failures.append(entry);
        }
      }).finally(()=>pending--);
      return tail;
    };
    const commit=shape=>change('board_add',{nonce:crypto.randomUUID(),shape});
    const undo=this.button('Undo my last stroke',async()=>{
      await tail;await refresh();
      const id=[...ids].reverse().find(i=>rows.get(i)?.mine);
      if(!id)throw Error('You have no strokes to undo.');
      return change('board_remove',{id});
    });
    moderation.append(this.button('Clear whiteboard',()=>{
      if(confirm('Remove all objects from this channel whiteboard for everyone?'))return change('board_clear',{});
    }));
    for(const name of ['pen','line','rectangle','ellipse','text'])tool.add(new Option(name,name));
    color.type='color';color.value='#2649b8';width.type='range';width.min='1';width.max='18';width.value='4';
    text.maxLength=180;text.placeholder='Whiteboard text';
    for(const [name,element] of [['Drawing tool',tool],['Ink color',color],['Stroke size',width],['Whiteboard text',text]])
      element.setAttribute('aria-label',name);
    const addText=this.button('Add text',()=>{
      if(!text.value.trim())throw Error('Enter text for the whiteboard.');
      return commit({tool:'text',color:color.value,width:+width.value,text:text.value,points:[[32,32+42*([...rows.values()].filter(r=>r.shape.tool==='text').length%15)]]});
    });
    tool.onchange=()=>{text.hidden=addText.hidden=tool.value!=='text';};
    tool.onchange();tools.hidden=moderation.hidden=true;tools.append(tool,color,width,text,addText,undo);
    const point=e=>{
      const rect=canvas.getBoundingClientRect();
      return [Math.max(0,Math.min(1280,Math.round((e.clientX-rect.left)*1280/rect.width))),
        Math.max(0,Math.min(720,Math.round((e.clientY-rect.top)*720/rect.height)))];
    };
    let pointer;
    canvas.onpointerdown=e=>{
      if(!editable||active||e.button!==0)return;
      if(tool.value==='text'&&!text.value.trim()){text.focus();return;}
      const p=point(e);
      active={tool:tool.value,width:+width.value,color:color.value,text:text.value,points:['pen','text'].includes(tool.value)?[p]:[p,p]};
      pointer=e.pointerId;canvas.setPointerCapture(pointer);redraw();
    };
    canvas.onpointermove=e=>{
      if(!active||e.pointerId!==pointer)return;
      const p=point(e);
      if(active.tool==='pen'){
        if(active.points.length>=512)active.points=active.points.filter((_,i)=>i%2===0);
        active.points.push(p);
      }else active.points[active.points.length-1]=p;
      redraw();
    };
    canvas.onpointerup=e=>{
      if(!active||e.pointerId!==pointer)return;
      const shape=active;active=null;commit(shape);
    };
    canvas.onpointercancel=canvas.onlostpointercapture=e=>{if(active&&pointer===e.pointerId){active=null;redraw();}};
    transcript.append(RoomUI.node('summary','Text and host moderation'),labels);
    box.append(RoomUI.node('summary','Shared whiteboard'),RoomUI.node('p','Visible to all channel members, including breakout rooms.'),
      tools,moderation,canvas,status,this.button('Export board PNG',async()=>{
        await tail;
        if(!ready||!epoch&&epoch!==0)throw Error('Wait for the board to finish loading.');
        const blob=await new Promise(resolve=>surface.toBlob(resolve,'image/png'));
        if(!blob)throw Error('PNG export failed.');
        RoomUI.download(blob,'whiteboard.png','image/png');
      }),failures,transcript);
    box.ontoggle=refresh;this.callStatus.after(box);this.boardPanel=box;
  }
  resourcesPanel(){
    const box=RoomUI.node('details'),list=RoomUI.node('section'),composer=RoomUI.node('div');
    const title=RoomUI.node('input'),url=RoomUI.node('input');
    title.maxLength=180;title.placeholder='Task or bookmark title';title.setAttribute('aria-label',title.placeholder);
    url.type='url';url.placeholder='Optional HTTPS bookmark';url.setAttribute('aria-label',url.placeholder);
    const progress=RoomUI.node('section');
    progress.setAttribute('aria-live','polite');
    this.resourcesBox=box;
    box.append(RoomUI.node('summary','Tasks, bookmarks and project updates'),progress,composer,list);
    this.feed.before(box);
    let timer,signature;
    const refresh=async()=>{
      clearTimeout(timer);if(!box.open||this.closed)return;
      try{
        const {items:rows,project}=await this.request('resources',{includeProgress:true});
        if(this.closed)return;
        const admin=['admin','owner'].includes(this.client.role);
        composer.hidden=this.client.role==='viewer';url.hidden=!admin;
        const key=JSON.stringify([rows,this.client.role,project]);
        if(signature===key)return;
        signature=key;list.replaceChildren();progress.replaceChildren();
        if(project?.sharing){
          progress.append(RoomUI.node('p',project.total===undefined?'Project unavailable':
            project.completed+' of '+project.total+' issues done · '+project.remaining+' points remaining'));
        }
        if(project?.manage){
          progress.append(this.button(project.sharing?'Stop sharing totals':'Share live project totals',async()=>{
            if(!project.sharing&&!confirm('Show current and future issue counts and remaining points to everyone in this private channel?'))return;
            await this.request('share_progress',{enabled:!project.sharing});
            await refresh();
          }));
        }
        if(!rows.length)list.textContent='No tasks or bookmarks yet.';
        for(const row of rows){
          const line=RoomUI.node('p');
          const act=async op=>{await this.request(op,{id:row.id,revision:row.revision});await refresh();};
          if(row.url){
            const link=RoomUI.node('a',row.label+' · '+new URL(row.url).hostname);
            link.href=row.url;link.target='_blank';link.rel='noopener noreferrer';line.append(link);
          }else{
            const toggle=this.button((row.done?'Reopen · ':'Complete · ')+row.label,()=>act('resource_toggle'));
            toggle.disabled=this.client.role==='viewer';toggle.setAttribute('aria-pressed',String(!!row.done));line.append(toggle);
          }
          line.append(RoomUI.node('small',' by '+row.name+' '));
          if(admin||row.mine)line.append(this.button('Remove item',()=>confirm('Remove '+row.label+'?')&&act('resource_delete')));
          list.append(line);
        }
      }catch(error){progress.replaceChildren();signature=null;this.status.textContent=error.message;}
      finally{if(box.open&&!this.closed)timer=setTimeout(refresh,5000);}
    };
    composer.append(title,url,this.button('Add to channel',async()=>{
      await this.request('resource_add',{label:title.value,url:url.hidden?'':url.value.trim()});
      title.value=url.value='';await refresh();
    }));
    box.ontoggle=refresh;
  }
  searchTools(){
    const panel=RoomUI.node('details'),from=RoomUI.node('input'),through=RoomUI.node('input');
    const fulltext=RoomUI.node('input');
    fulltext.maxLength=150;fulltext.placeholder='Words, "exact phrase" or prefix*';
    fulltext.setAttribute('aria-label','Full-text message search');
    panel.append(RoomUI.node('summary','Advanced message search'),fulltext,this.button('Apply full text',()=>{
      this.fulltext=fulltext.value.trim();this.before=null;return this.refresh();
    }),RoomUI.node('small',' Full text combines with the message filters above. '));
    for(const [field,text] of [[from,'From UTC'],[through,'Through UTC']]){
      field.type='date';const label=RoomUI.node('label',text);label.append(field);panel.append(label);
    }
    const search=term=>{
      if(term.length>200)throw Error('Shorten the search.');
      this.thread=undefined;this.search.value=term;this.before=null;return this.refresh();
    };
    panel.append(this.button('Apply dates',()=>{
      if(from.value&&through.value&&from.value>through.value)throw Error('Check the date order.');
      const terms=this.search.value.split(/\s+/).filter(t=>t&&!/^(before|after):/.test(t));
      if(from.value)terms.push('after:'+from.value);
      if(through.value)terms.push('before:'+new Date(through.valueAsNumber+86400000).toISOString().slice(0,10));
      return search(terms.join(' '));
    }),this.button('Saved messages',()=>search('is:saved')),this.button('Pinned messages',()=>search('is:pinned')),
    this.button('Reset message search',()=>{from.value=through.value=fulltext.value=this.fulltext='';return search('');}));
    this.feed.before(panel);
  }
  directMessages(){
    const panel=RoomUI.node('details'),directory=RoomUI.node('div'),history=RoomUI.node('section'),editor=RoomUI.node('section');
    const heading=RoomUI.node('h4'),status=RoomUI.node('output');
    panel.append(RoomUI.node('summary','Direct and group messages'),RoomUI.node('p','Opt in to list your display name for room members. Conversations are stored on the room server under its retention and hold policies. Leaving the directory stops new messages but preserves history.'),directory,heading,history,editor,status);
    this.feed.before(panel);
    let thread,before,timer,sequence=0,lastBody;
    const refresh=async()=>{
      clearTimeout(timer);
      if(!panel.open||!thread||this.closed)return;
      const ticket=++sequence;
      try{
        const rows=await this.request('direct_page',{thread,before});
        if(ticket!==sequence||this.closed)return;
        status.textContent='';
        const signature=JSON.stringify([thread,before,rows]);
        if(signature===lastBody)return;
        lastBody=signature;history.replaceChildren();
        if(rows.length===50)history.append(this.button('Older private messages',()=>{before=rows[0].id;return refresh();}));
        if(!rows.length)history.textContent='No messages on this page.';
        for(const row of rows){
          const article=RoomUI.node('article');
          article.append(RoomUI.node('strong',(row.mine?'You':row.name)+' · '+new Date(row.sent*1000).toLocaleString()),this.formatted(row.body));
          history.append(article);
        }
        if(before)history.append(this.button('Latest private messages',()=>{before=undefined;return refresh();}));
      }catch(e){status.textContent=e.message;}
      finally{if(ticket===sequence&&!before&&panel.open&&!this.closed)timer=setTimeout(refresh,3000);}
    };
    const drafts=new Map();
    const open=(id,names)=>{
      thread=id;before=undefined;lastBody=null;heading.textContent='With '+names.join(', ');
      const input=RoomUI.node('textarea');input.maxLength=4000;input.setAttribute('aria-label','Direct message');
      input.value=drafts.get(id)?.body||'';
      input.oninput=()=>drafts.set(id,{body:input.value,nonce:crypto.randomUUID()});
      editor.replaceChildren(input,this.button('Send direct message',async()=>{
        const msg=drafts.get(id);if(!msg?.body.trim())return;
        await this.request('direct_send',{thread:id,...msg});
        if(drafts.get(id)===msg){drafts.delete(id);input.value='';}
        if(thread===id){before=undefined;await refresh();}
      }));
      refresh();
    };
    const load=async selected=>{
      const {people,threads,enabled}=await this.request('direct_directory');
      directory.replaceChildren(this.button(enabled?'Leave direct directory':'Join direct directory',async()=>{
        await this.request('direct_opt',{enabled:!enabled});await load();
      }),this.button('Refresh conversations',()=>load()));
      const picker=RoomUI.node('fieldset');picker.append(RoomUI.node('legend','Select up to 15 people'));
      for(const [id,name] of Object.entries(people)){
        const check=RoomUI.node('input'),label=RoomUI.node('label',name+' · '+id.slice(0,8));
        check.type='checkbox';check.value=id;label.prepend(check);picker.append(label);
      }
      if(Object.keys(people).length)directory.append(picker,this.button('Open conversation',async()=>{
        const members=Array.from(picker.querySelectorAll('input:checked'),n=>n.value);
        const result=await this.request('direct_open',{members});await load(result.id);
      }));
      else if(enabled)directory.append(RoomUI.node('p','No other participants have opted in.'));
      for(const [id,names] of Object.entries(threads))directory.append(this.button(names.join(', '),()=>open(id,names)));
      if(selected&&threads[selected])open(selected,threads[selected]);else refresh();
    };
    panel.ontoggle=()=>{if(panel.open)load().catch(e=>status.textContent=e.message);else clearTimeout(timer);};
    this.directPanel=panel;
  }
  audiencePanel(){
    const panel=RoomUI.node('details'),feed=RoomUI.node('section'),tools=RoomUI.node('div'),status=RoomUI.node('output');
    panel.append(RoomUI.node('summary','Audience Q&A, polls and quizzes'),tools,status,feed);
    this.controls.before(panel);
    const compose=(admin)=>{
      tools.replaceChildren();
      const kind=RoomUI.node('select'),body=RoomUI.node('textarea'),choices=RoomUI.node('textarea'),correct=RoomUI.node('input');
      kind.setAttribute('aria-label','Audience post type');kind.add(new Option('Question','question'));
      if(admin){kind.add(new Option('Poll','poll'));kind.add(new Option('Quiz','quiz'));}
      body.maxLength=800;body.placeholder='Question for the meeting';body.setAttribute('aria-label',body.placeholder);
      choices.placeholder='One choice per line, 2–8 choices';choices.setAttribute('aria-label',choices.placeholder);
      correct.type='number';correct.min=1;correct.max=8;correct.value=1;
      const label=RoomUI.node('label','Correct choice number ');label.append(correct);
      kind.onchange=()=>{choices.hidden=kind.value==='question';label.hidden=kind.value!=='quiz';};kind.onchange();
      let nonce=crypto.randomUUID();
      for(const field of [kind,body,choices,correct])field.oninput=()=>nonce=crypto.randomUUID();
      tools.append(RoomUI.node('p',admin?'Publish to this room or moderate submissions below.':'Hosts review questions before publication. Published questions include your room name.'),kind,body,choices,label,this.button('Submit to audience panel',async()=>{
        const sent=nonce;
        await this.request('audience_post',{body:body.value,kind:kind.value,choices:choices.value.trim().split('\n'),correct:Number(correct.value)-1,nonce});
        if(sent===nonce){body.value='';choices.value='';nonce=crypto.randomUUID();}
        before=undefined;await refresh();
      }));
    };
    let before,signature,admin,timer,sequence=0;
    const refresh=async()=>{
      clearTimeout(timer);
      if(!panel.open||this.closed)return;
      const ticket=++sequence;
      try{
        const result=await this.request('audience',{before});
        if(ticket!==sequence||this.closed)return;
        if(admin!==result.admin){admin=result.admin;compose(admin);}
        status.textContent=result.items.length?'':'No audience posts on this page.';
        const next=JSON.stringify([before,result]);
        if(signature===next)return;
        signature=next;feed.replaceChildren();
        for(const item of result.items){
          const row=RoomUI.node('article'),id=item.id;
          row.append(RoomUI.node('strong',item.kind+' · '+item.name+' · '+item.state),RoomUI.node('p',item.body));
          if(item.answer)row.append(RoomUI.node('p','Host answer · '+item.answer));
          const change=async(state,answer)=>{
            await this.request('audience_moderate',{id,revision:item.revision,state,answer});await refresh();
          };
          if(item.state==='live'||item.state==='closed'){
            const options=item.kind==='question'?['Upvote']:item.choices;
            options.forEach((text,index)=>{
              const selected=item.selected===index,show=admin||item.state==='closed'||item.kind!=='quiz';
              const button=this.button(text+(show?' · '+item.counts[index]:'')+(selected?' · selected':'')+(item.correct===index?' · correct':''),async()=>{
                await this.request('audience_vote',{id,choice:selected?null:index});await refresh();
              });
              button.disabled=item.state!=='live';button.setAttribute('aria-pressed',String(selected));row.append(button);
            });
          }
          if(admin&&item.state==='pending')row.append(this.button('Publish question',()=>change('live')));
          if(admin&&item.state==='live')row.append(this.button(item.kind==='question'?'Answer question':'End voting',()=>{
            const answer=item.kind==='question'?prompt('Publish host answer'):undefined;
            if(answer!==null)return change('closed',answer);
          }));
          if(admin&&['pending','live'].includes(item.state))row.append(this.button('Dismiss',()=>confirm('Dismiss this audience post?')&&change('dismissed')));
          feed.append(row);
        }
        if(result.items.length===40)feed.append(this.button('Earlier audience posts',()=>{before=result.items.at(-1).id;return refresh();}));
        if(before)feed.append(this.button('Latest audience posts',()=>{before=undefined;return refresh();}));
      }catch(error){status.textContent=error.message;}
      finally{if(ticket===sequence&&panel.open&&!this.closed)timer=setTimeout(refresh,4000);}
    };
    panel.ontoggle=refresh;
  }
  sharedRecordings(){
    const panel=RoomUI.node('details'),list=RoomUI.node('section');
    panel.append(RoomUI.node('summary','Recordings shared with me'),list);
    this.controls.before(panel);
    const load=async()=>{
      const rows=await this.request('shared_recordings');
      list.replaceChildren();
      if(!rows.length)list.textContent='No active recording grants.';
      for(const row of rows){
        const line=RoomUI.node('p',row.name+' · '+(row.size/1048576).toFixed(2)+' MiB · expires '+new Date(row.deadline*1000).toLocaleString());
        const progress=RoomUI.node('progress');progress.max=row.size;progress.value=0;
        let cancelled=false;
        const cancel=this.button('Cancel download',()=>{cancelled=true;});cancel.hidden=true;
        line.append(this.button('Download recording',async()=>{
          cancelled=false;cancel.hidden=false;progress.value=0;
          try{
            const chunks=[];
            while(progress.value<row.size){
              if(cancelled||this.closed)return;
              const part=await this.request('recording_chunk',{id:row.id,offset:progress.value});
              const block=Uint8Array.from(atob(part.content),c=>c.charCodeAt(0));
              if(!block.length)throw Error('Empty recording block.');
              chunks.push(block);progress.value+=block.length;
            }
            if(cancelled||this.closed)return;
            const blob=new Blob(chunks);
            const hash=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer());
            if(Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,'0')).join('')!==row.digest)
              throw Error('Recording integrity check failed.');
            if(!cancelled&&!this.closed)RoomUI.download(blob,row.name,'application/octet-stream');
          }finally{cancel.hidden=true;}
        }),progress,cancel);list.append(line);
      }
    };
    panel.ontoggle=()=>{if(panel.open)load().catch(e=>list.textContent=e.message);};
  }
  presentationControl(call,link,name,channel){
    if(link.control||channel.label!=='highhx-presentation-v1'){channel.close();return;}
    const panel=RoomUI.node('section'),status=RoomUI.node('output'),actions=RoomUI.node('section');
    let session='',deadline=0,expiry,windowStart=0,events=0;
    const send=(command,key)=>{
      if(channel.readyState!=='open'||channel.bufferedAmount>16384)return false;
      channel.send(JSON.stringify([command,key]));return true;
    };
    const end=()=>{
      session='';actions.hidden=true;clearTimeout(expiry);
    };
    const grant=this.button('Allow presentation control for 2 minutes',()=>{
      const surface=call.presentation;
      if(!surface?.track||!call.allowShare||this.call!==call||channel.readyState!=='open')return;
      if(!confirm('Let '+name+' control zoom, pan and the pointer on your shared presentation for two minutes? This does not allow device input.'))return;
      if(this.call===call&&surface===call.presentation&&call.allowShare&&channel.readyState==='open')surface.grant(link.control);
    });
    grant.hidden=true;actions.hidden=true;
    for(const [code,label] of [['left','Left'],['up','Up'],['down','Down'],['right','Right'],['in','Zoom in'],['out','Zoom out'],['reset','Reset view']]){
      actions.append(this.button(label,()=>{
        if(!session||performance.now()>=deadline||!send(code,session)){end();throw Error('Control has ended.');}
      }));
    }
    actions.prepend(RoomUI.node('p','Control '+name+'’s presentation · pan, pointer and zoom only'));
    actions.append(this.button('Release control',()=>{if(session)send('release',session);end();}));
    panel.append(grant,status,actions);link.tile.insertBefore(panel,link.tile.lastChild);
    link.control={name,send,
      refresh:()=>{grant.hidden=!(call.presentation?.track&&call.allowShare&&channel.readyState==='open');},
      close:()=>{end();call.presentation?.revoke(link.control);panel.remove();}
    };
    channel.onopen=link.control.refresh;
    channel.onclose=link.control.close;
    channel.onmessage=event=>{
      if(this.call!==call||typeof event.data!=='string'||event.data.length>120)return;
      const now=performance.now();
      if(now-windowStart>1000){events=0;windowStart=now;}
      if(++events>30){link.control.close();channel.close();return;}
      let payload;
      try{payload=JSON.parse(event.data);}catch{return;}
      if(!Array.isArray(payload)||payload.length!==2)return;
      const [op,key]=payload;
      if(typeof key!=='string'||!/^[a-f0-9-]{36}$/.test(key))return;
      if(op==='grant'){
        end();session=key;deadline=now+120000;actions.hidden=false;expiry=setTimeout(end,120000);
      }else if(op==='end'){
        if(key===session)end();
      }else if(call.allowShare&&link.pc.connectionState==='connected'){
        call.presentation?.command(link.control,key,op);
      }
    };
    link.control.refresh();
  }
  privateChat(call,link,name,initiate){
    const panel=RoomUI.node('details'),title=RoomUI.node('summary','Private chat'),feed=RoomUI.node('section');
    const input=RoomUI.node('textarea'),status=RoomUI.node('output','Connecting…');
    input.maxLength=1500;input.rows=2;input.setAttribute('aria-label','Private message to '+name);
    feed.setAttribute('role','log');feed.style.cssText='max-height:12em;overflow:auto';
    let channel,unread=0,last=0,burst=0;
    const add=(sender,body)=>{
      feed.append(RoomUI.node('p',sender+' · '+body));
      while(feed.childElementCount>100)feed.firstChild.remove();
      feed.scrollTop=feed.scrollHeight;
    };
    const send=this.button('Send privately',()=>{
      if(channel?.readyState!=='open'||channel.bufferedAmount>65536)throw Error('Private connection unavailable or busy.');
      const body=input.value.trim();if(!body)return;
      channel.send(body);add('You',body);input.value='';
    });
    send.disabled=true;
    panel.append(title,RoomUI.node('p','Only this call connection. The last 100 messages disappear on disconnect. Recipients can save copies.'),feed,input,send,status);
    panel.ontoggle=()=>{if(panel.open){unread=0;title.textContent='Private chat';}};
    link.tile.insertBefore(panel,link.tile.lastChild);
    const bind=next=>{
      if(channel||next.label!=='highhx-direct-text-v1'){next.close();return;}
      channel=next;
      channel.onopen=()=>{status.textContent='Connected';send.disabled=false;};
      channel.onclose=()=>{status.textContent='Disconnected';send.disabled=true;feed.replaceChildren();input.value='';};
      channel.onerror=()=>{status.textContent='Private delivery interrupted.';};
      channel.onmessage=event=>{
        if(call!==this.call||typeof event.data!=='string'||event.data.length>1500||!event.data.trim())return;
        const now=performance.now();if(now-last>10000){last=now;burst=0;}
        if(++burst>30){channel.close();return;}
        add(name,event.data);
        if(!panel.open)title.textContent='Private chat ('+(++unread)+')';
      };
    };
    if(initiate)bind(link.pc.createDataChannel('highhx-direct-text-v1'));
    if(initiate)this.presentationControl(call,link,name,link.pc.createDataChannel('highhx-presentation-v1'));
    link.pc.ondatachannel=event=>{
      if(event.channel.label==='highhx-presentation-v1')this.presentationControl(call,link,name,event.channel);
      else bind(event.channel);
    };
  }
  layoutCall(call){
    let loudest=null,volume=0.025;
    if(call.follow)for(const [id,link] of call.links){
      if(link.volume>volume){volume=link.volume;loudest=id;}
    }
    if(loudest)call.speaker=loudest;
    const focus=call.spotlight||call.pinned||(call.follow?call.speaker:null);
    for(const [id,link] of call.links){
      link.media.width=id===focus?520:260;
      link.tile.style.order=id===focus?'-1':'0';
      link.pin.textContent=call.pinned===id?'Unpin':'Pin';
      if(link.spot)link.spot.textContent=call.spotlight===id?'End spotlight':'Spotlight';
    }
    call.preview.width=focus===call.peer?520:210;
    call.preview.style.order=focus===call.peer?'-1':'0';
  }
  directControls(call){
    const follow=this.button('Speaker view',()=>{
      call.follow=!call.follow;call.pinned=null;call.speaker=null;
      follow.textContent=call.follow?'Gallery view':'Speaker view';this.layoutCall(call);
    });
    this.controls.append(follow);
    if(['admin','owner'].includes(this.client.role))this.controls.append(this.button('Spotlight my presentation',()=>this.request('call_feedback',{peer:call.peer,target:call.peer,control:'spotlight'})),
      this.button('Clear spotlight',()=>this.request('call_feedback',{peer:call.peer,target:call.peer,control:'clear'})));
    const hand=this.button('Raise hand',async()=>{
      const raised=!call.raised;
      await this.request('call_feedback',{peer:call.peer,raised});
      call.raised=raised;hand.textContent=raised?'Lower hand':'Raise hand';
      hand.setAttribute('aria-pressed',String(raised));
    });
    call.feedback=RoomUI.node('output');call.feedback.setAttribute('aria-live','polite');
    this.controls.append(hand);
    for(const emoji of ['👍','👏','❤️','😂'])this.controls.append(this.button(emoji,()=>this.request('call_feedback',{peer:call.peer,emoji})));
    this.controls.append(call.feedback);
    const supported=navigator.mediaDevices.getSupportedConstraints();
    for(const [key,label] of [['noiseSuppression','Noise suppression'],['echoCancellation','Echo cancellation'],['autoGainControl','Automatic microphone gain']]){
      if(!supported[key])continue;
      const field=RoomUI.node('label',label),check=RoomUI.node('input');
      check.type='checkbox';field.prepend(check);this.controls.append(field);
      const track=()=>call.stream.getAudioTracks()[0];
      check.checked=!!track().getSettings()[key];
      check.onchange=async()=>{
        check.disabled=true;
        try{
          const next={...call.audioSettings,[key]:{exact:check.checked}};
          await track().applyConstraints(next);call.audioSettings=next;
        }catch(error){this.callStatus.textContent=error.message;}
        finally{check.checked=!!track()?.getSettings()[key];check.disabled=false;}
      };
    }
  }
  sharedBoards(){
    const panel=RoomUI.node('details'),picker=RoomUI.node('select'),cards=RoomUI.node('section');
    picker.setAttribute('aria-label','Shared project');
    const feedback=RoomUI.node('output');
    let generation=0;
    const load=async()=>{
      const ticket=++generation,uid=picker.value;
      cards.replaceChildren();
      if(!uid)return;
      try{
        const result=await this.request('board',{uid});
        if(this.closed||generation!==ticket)return;
        feedback.textContent=result.tasks.length+' cards';
        for(const task of result.tasks){
          const row=RoomUI.node('article');
          row.append(RoomUI.node('strong',task.title),RoomUI.node('p',
            [task.status,task.assignee,task.priority,task.due,task.points+' pts'].filter(Boolean).join(' · ')));
          if(result.move){
            const status=RoomUI.node('select');
            status.setAttribute('aria-label','Status for '+task.title);
            for(const state of ['backlog','todo','doing','done'])status.add(new Option(state,state));
            status.value=task.status;
            const move=this.button('Move card',async()=>{
              if(status.value===task.status)return;
              await this.request('move_card',{uid,id:task.id,revision:task.revision,status:status.value});
              const approval=result.approval.includes(status.value);
              await load();
              if(approval)feedback.textContent='Pending owner approval';
            });
            status.onchange=()=>move.textContent=result.approval.includes(status.value)?'Request approval':'Move card';
            row.append(status,move);
          }
          cards.append(row);
        }
      }catch(error){feedback.textContent=error.message;}
    };
    const refresh=async()=>{
      generation++;cards.replaceChildren();
      const old=picker.value;picker.replaceChildren();
      try{
        const rows=await this.request('boards');
        if(this.closed)return;
        for(const row of rows)picker.add(new Option(row.name,row.uid,false,row.uid===old));
        feedback.textContent=rows.length?'':'No projects shared with your team in this room.';
        await load();
      }catch(error){feedback.textContent=error.message;}
    };
    picker.onchange=load;
    panel.append(RoomUI.node('summary','Shared Agile boards'),picker,this.button('Refresh boards',refresh),feedback,cards);
    panel.ontoggle=()=>{if(panel.open)refresh();};
    this.root.prepend(panel);
  }
  button(label,fn){
    return RoomUI.button(label,async e=>{
      const b=e.currentTarget;b.disabled=true;
      try{await fn();}catch(error){this.status.textContent=error.message;}
      finally{b.disabled=false;}
    });
  }
  focusMeeting(){
    const panel=this.root.querySelector('[data-agenda]'),target=this.targetMeeting;
    if(!panel||!target||this.closed)return;
    this.targetMeeting=null;panel.open=true;
    panel.querySelector('summary').after(RoomUI.node('p',target.title+' · '+new Date(target.starts*1000).toLocaleString()));
    panel.scrollIntoView({block:'center'});
  }
  agenda(){
    const panel=RoomUI.node('details'),list=RoomUI.node('section'),status=RoomUI.node('output');
    panel.append(RoomUI.node('summary','Meeting calendar'),list,status);
    panel.dataset.agenda='';this.controls.before(panel);
    const admin=['owner','admin'].includes(this.role);
    const calendar=event=>{
      const stamp=value=>new Date(value*1000).toISOString().replace(/[-:]/g,'').replace('.000','');
      const title=event.title.replace(/[\x00-\x1f]/g,' ').replace(/[\\,;]/g,c=>'\\'+c);
      const lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//HIGHHX//Meet//EN','BEGIN:VEVENT',
        'UID:'+this.client.room+'-'+event.id+'@highhx.local','DTSTAMP:'+stamp(Date.now()/1000),
        'DTSTART:'+stamp(event.starts),'DTEND:'+stamp(event.ends),'SUMMARY:'+title,'BEGIN:VALARM',
        'TRIGGER:-PT10M','ACTION:DISPLAY','DESCRIPTION:HIGHHX meeting','END:VALARM','END:VEVENT','END:VCALENDAR',''];
      const link=RoomUI.node('a','Add to calendar');
      link.download='meeting.ics';link.href='data:text/calendar;charset=utf-8,'+encodeURIComponent(lines.join('\r\n'));
      return link;
    };
    const refresh=async()=>{
      try{
        const events=await this.request('event_list');
        list.replaceChildren();
        if(!events.length)list.textContent='No upcoming meetings.';
        for(const event of events){
          const row=RoomUI.node('p',event.title+' · '+new Date(event.starts*1000).toLocaleString()+' · '+((event.ends-event.starts)/60)+' min ');
          if(this.client.namespace==='owner'&&typeof contextNote==='function')
            row.append(this.button('Private meeting note',()=>contextNote({kind:'meeting',room:this.client.room,event:event.id},()=>{
              document.getElementById('collaboration-workspace')?.close();
              document.getElementById('project-workspace')?.close();
            })));
          row.append(calendar(event),this.button(event.enrolled?'Cancel registration':'Register for session',async()=>{
            if(!event.enrolled&&!confirm('Share your room display name with meeting administrators? Registration does not override admission controls.'))return;
            await this.request('register_event',{id:event.id,attending:!event.enrolled});await refresh();
          }));
          if(admin){
            const roster=RoomUI.node('section');
            row.append(this.button('Registrations',async()=>{
              const people=await this.request('event_roster',{id:event.id});
              roster.replaceChildren(RoomUI.node('strong',people.length+' registered'));
              for(const person of people)roster.append(RoomUI.node('div',person.name+' · '+new Date(person.registered*1000).toLocaleString()));
              if(people.length)roster.append(this.button('Download registration report',()=>RoomUI.download(JSON.stringify(people,null,2),'registrations-'+event.id+'.json','application/json')));
            }),roster);
          }
          if(admin&&event.starts*1000>Date.now())row.append(this.button('Cancel session',async()=>{
            if(confirm('Cancel this session?')){await this.request('cancel_meeting',{id:event.id});await refresh();}
          }));
          list.append(row);
        }
      }catch(error){status.textContent=error.message;}
    };
    panel.ontoggle=()=>{if(panel.open)refresh();};
    panel.append(this.button('Refresh calendar',refresh));
    if(!admin)return;
    const reports=RoomUI.node('section');
    let cursor;
    const page=this.button('Earlier records',()=>analytics(true));
    page.hidden=true;
    const analytics=async append=>{
      const result=await this.request('event_analytics',append?{before:cursor}:{});
      if(!append)reports.replaceChildren(RoomUI.node('p','Room activity during scheduled time windows. Direct attendance merges overlapping devices per membership. SFU attendance requires signed LiveKit webhooks. Only completed SFU visits contribute minutes. Counts depend on retained logs.'));
      if(!result.reports.length&&!append)reports.append(RoomUI.node('p','No meetings have started.'));
      for(const event of result.reports){
        const summary=RoomUI.node('details');
        summary.append(RoomUI.node('summary',event.title+' · '+new Date(event.starts*1000).toLocaleString()),
          RoomUI.node('p',event.registrations+' registered · '+event.registeredDirectMembers+' registered attendees on direct calls · '+event.directMembers+' total direct members · '+event.directPeak+' simultaneous · '+event.directMemberMinutes+' member-minutes · '+event.sfuTickets+' SFU tickets'),
          RoomUI.node('p',event.observedMembers+' distinct memberships across transports · '+event.registeredAttendees+' registered attendees · '+event.sfuMembers+' SFU members · '+event.sfuConfirmedMemberMinutes+' confirmed SFU member-minutes · '+event.sfuUnconfirmedDepartures+' SFU visits without a departure'),
          this.button('Export analytics',()=>RoomUI.download(JSON.stringify(event,null,2),'meeting-'+event.id+'.json','application/json')));
        for(const [kind,count] of Object.entries(event.audienceItems))summary.append(RoomUI.node('p',kind+' · '+count));
        reports.append(summary);
      }
      cursor=result.before;page.hidden=!cursor;
    };
    panel.append(this.button('Meeting analytics',()=>analytics(false)),reports,page);
    const fields=RoomUI.node('div');
    fields.innerHTML=`<label>Session title <input maxlength="150"></label>
      <label>Local start <input type="datetime-local"></label>
      <label>Minutes <input type="number" min="1" max="1440" value="30"></label>
      <label>Occurrences <input type="number" min="1" max="52" value="1"></label>
      <label>Interval (fixed UTC) <select><option value="7">Weekly</option><option value="1">Daily</option>
      <option value="14">Every two weeks</option><option value="28">Every four weeks</option></select></label>`;
    const [title,start,minutes,count,interval]=fields.querySelectorAll('input,select');
    const report=RoomUI.node('div');
    const templates=RoomUI.node('details'),options=RoomUI.node('div');
    const renderTemplates=rows=>{
      options.replaceChildren();
      if(!rows.length)options.textContent='No scheduling templates.';
      for(const row of rows){
        const line=RoomUI.node('div');
        line.append(this.button('Use '+row.title,()=>{
          title.value=row.title;minutes.value=row.minutes;count.value=row.count;interval.value=row.interval;start.focus();
        }),this.button('Delete template',async()=>{
          if(confirm('Delete '+row.title+'?'))renderTemplates(await this.request('remove_template',{title:row.title}));
        }));
        options.append(line);
      }
    };
    templates.append(RoomUI.node('summary','Scheduling templates'),this.button('Save scheduling template',async()=>{
      if(!title.value.trim())throw Error('Enter a session title.');
      if(confirm('Save settings for '+title.value+' and replace any template with that title?'))
        renderTemplates(await this.request('save_template',{title:title.value,minutes:+minutes.value,count:+count.value,interval:+interval.value}));
    }),options);
    templates.ontoggle=()=>{if(templates.open)this.request('event_templates').then(renderTemplates).catch(e=>status.textContent=e.message);};
    panel.append(fields,templates,this.button('Schedule',async()=>{
      const result=await this.request('schedule',{title:title.value,starts:Date.parse(start.value)/1000,
        minutes:+minutes.value,count:+count.value,interval:+interval.value});
      status.textContent='Scheduled '+result.created+' sessions';await refresh();
    }),this.button('Show room attendance',async()=>{
      const fetchPage=before=>this.request('attendance',{paged:true,before});
      const first=await fetchPage();
      const rows=first.visits;
      const title=RoomUI.node('h4');
      report.replaceChildren(title);
      if(rows.length)report.append(this.button('Export visits as CSV',async()=>{
        const visits=[];
        let next;
        do{
          const page=await fetchPage(next);
          if(this.closed)return;
          visits.push(...page.visits);next=page.before;
        }while(next);
        const cell=value=>{
          const text=String(value).replace(/[\x00-\x1f]/g,' ');
          return '"'+(/^\s*[=+@-]/.test(text)?"'":'')+text.replace(/"/g,'""')+'"';
        };
        const iso=value=>value?new Date(value*1000).toISOString():'';
        const table=[['Participant','Joined UTC','Departed UTC','Duration seconds','Status']];
        for(const visit of visits)table.push([visit.name,iso(visit.joined),iso(visit.departed),
          visit.departed?Math.max(0,Math.round(visit.departed-visit.joined)):'',visit.reason||'active']);
        RoomUI.download(table.map(values=>values.map(cell).join(',')).join('\r\n')+'\r\n',
          'meeting-visits.csv','text/csv;charset=utf-8');
      }));
      let cursor,count=0;
      const older=this.button('Older visits',async()=>render(await fetchPage(cursor)));
      const render=page=>{
        for(const row of page.visits){
          const duration=row.departed??row.seen;
          report.append(RoomUI.node('p',row.name+' · '+new Date(row.joined*1000).toLocaleString()+
            (duration?' · '+Math.max(0,Math.round((duration-row.joined)/60))+' min':'')+' · '+(row.reason||'active')));
        }
        count+=page.visits.length;cursor=page.before;
        title.textContent='Room visits · '+count+(cursor?' shown':'');
        older.hidden=!cursor;report.append(older);
      };
      render(first);
    }),report);
  }
  showSeat(seat){
    if(!seat||this.closed||seat.epoch===this.groupEpoch)return;
    if(this.groupEpoch!==undefined&&this.call){
      this.leave();
      this.callStatus.textContent='Groups changed. Join again to enter your assigned session.';
    }
    this.groupEpoch=seat.epoch;
    this.groupLabel.textContent=seat.group?'Breakout '+seat.group+' · Messages and documents remain visible to the entire room.':'Main meeting';
  }
  breakoutPanel(){
    const panel=RoomUI.node('details'),roster=RoomUI.node('div'),status=RoomUI.node('output');
    panel.append(RoomUI.node('summary','Breakout groups'),
      RoomUI.node('p','Assign groups 1–20 or leave people in the main meeting. Changing assignments ends current calls. Everyone must rejoin. Only audio, video and screen sharing are separated.'),
      roster,status);
    let version=0;
    const load=async()=>{
      const request=++version;
      const {members,assignments,epoch}=await this.request('breakouts');
      if(this.closed||version!==request)return;
      const inputs=new Map();
      roster.replaceChildren();
      for(const [id,name] of Object.entries(members)){
        const label=RoomUI.node('label',name+' · '+id.slice(0,8)+' ');
        const picker=RoomUI.node('select');
        picker.add(new Option('Main meeting','0'));
        for(let i=1;i<=20;i++)picker.add(new Option('Breakout '+i,String(i)));
        picker.value=String(assignments[id]||0);
        inputs.set(id,picker);label.append(picker);roster.append(label);
      }
      const apply=async clear=>{
        if(!confirm('End current calls and require everyone to rejoin?'))return;
        const next={};
        if(!clear)for(const [id,picker] of inputs)if(+picker.value)next[id]=+picker.value;
        await this.request('assign_breakouts',{epoch,assignments:next});
        status.textContent=clear?'Everyone can rejoin the main meeting.':'Assignments saved. Participants can rejoin.';
        await load();
      };
      roster.append(this.button('Apply groups',()=>apply(false)),this.button('Bring everyone back',()=>apply(true)));
    };
    panel.append(this.button('Refresh roster',load));
    panel.ontoggle=()=>{if(panel.open)load().catch(error=>status.textContent=error.message);};
    this.controls.before(panel);
  }
  async policy(){
    const policy=await this.request('policy');
    if(this.closed)return;
    if(this.descriptionVersion==null)this.description.textContent=policy.description;
    if(policy.sfu){
      this.root.querySelector('[data-network]').textContent='LiveKit meeting · media passes through the configured conferencing server.';
      this.root.querySelector('[data-webinar]').parentElement.hidden=false;
    }
    if(this.role!=='owner'&&!this.client.cohost){
      clearTimeout(this.lobbyTimer);
      this.lobby?.remove();this.lobby=null;this.lobbyKey=null;
      return;
    }
    if(!this.lobby){
      if(this.role==='owner')this.breakoutPanel();
      this.lobby=RoomUI.node('div');this.controls.before(this.lobby);
      this.watchLobby();
    }
    if(this.role!=='owner')return;
    const panel=this.root.querySelector('[data-policy]');
    panel.hidden=false;
    if(panel.dataset.ready)return;
    panel.dataset.ready='yes';
    const input=name=>panel.querySelector('[data-'+name+']');
    const flags=['delegate_hosts','hold','announcements','locked','waiting','webinar','restrict_share'];
    for(const flag of flags)input(flag).checked=!!policy[flag];
    for(const name of ['slow_seconds','repeat_seconds'])input(name).value=policy[name];
    input('record-mode').value=policy.record_mode;
    input('days').value=policy.days;
    if(policy.sfu||policy.encryptedMedia){
      const encryption=RoomUI.node('details'),secret=RoomUI.node('input');
      secret.type='password';secret.autocomplete='off';secret.readOnly=true;
      secret.setAttribute('aria-label','New media key');secret.hidden=true;
      const change=this.button('',async()=>{
        if(!confirm('Change media encryption for future sessions? Everyone must leave before changing this policy.'))return;
        const answer=await this.request('media_encryption',{previous:policy.encryptedMedia,enabled:!policy.encryptedMedia});
        policy.encryptedMedia=answer.enabled;label();
      });
      const label=()=>{
        change.textContent=policy.encryptedMedia?'Disable encrypted SFU media':'Require encrypted SFU media';
        this.root.querySelector('[data-network]').textContent=policy.encryptedMedia?
          'LiveKit · end-to-end encrypted media required. Chat and participant metadata are separate.':'LiveKit · transport encryption only.';
      };
      label();
      encryption.append(RoomUI.node('summary','End-to-end media encryption'),RoomUI.node('p',
        'Distribute a fresh 256-bit key through an independently verified secure channel. Never post it in room chat. Renew it when membership changes. Server recording and livestreaming are unavailable in encrypted sessions.'),
        change,this.button('Generate new key',()=>{
          secret.value=Array.from(crypto.getRandomValues(new Uint8Array(32)),n=>n.toString(16).padStart(2,'0')).join('');
          secret.hidden=false;secret.focus();secret.select();
        }),secret,this.button('Clear generated key',()=>{secret.value='';secret.hidden=true;}));
      panel.append(encryption);
    }


    const log=RoomUI.node('details'),entries=RoomUI.node('ol');
    let before;
    const older=this.button('Older events',()=>load(true));
    older.hidden=true;
    const refresh=this.button('Load latest events',()=>load(false));
    const load=async append=>{
      refresh.disabled=older.disabled=true;
      try{
        const page=await this.request('meeting_log',append?{before}:{});
        if(!append)entries.replaceChildren();
        if(!page.events.length&&!append)entries.append(RoomUI.node('li','No access events recorded.'));
        for(const row of page.events){
          entries.append(RoomUI.node('li',new Date(row.created*1000).toLocaleString()+' · '+row.name+' ('+row.role+' / '+row.member+') · '+row.event+' '+row.subject));
        }
        before=page.before;
        older.hidden=!before;
      }finally{refresh.disabled=older.disabled=false;}
    };
    log.append(RoomUI.node('summary','Meeting access log'),RoomUI.node('p','Admission, policy, ticket and direct call events. Ticket issuance does not prove attendance. Room retention applies.'),refresh,
      this.button('Export log as JSON',async()=>{
        const parts=[];
        let cursor;
        do{
          const page=await this.request('meeting_log',cursor?{before:cursor}:{});
          if(this.closed)return;
          if(page.events.length)parts.push(JSON.stringify(page.events).slice(1,-1));
          cursor=page.before;
          if(parts.length>500)throw new Error('Export exceeds 100,000 events.');
        }while(cursor);
        RoomUI.download('['+parts.join(',')+']','meeting-access.json','application/json');
      }),entries,older);
    panel.append(log);
    panel.append(this.button('Apply policies',async()=>{
      const days=Number(input('days').value);
      if(days&&!input('hold').checked&&!confirm('Older message bodies will be permanently cleared on access. Apply retention?'))return;
      const description=this.description.textContent;
      const slow_seconds=input('slow_seconds').valueAsNumber,repeat_seconds=input('repeat_seconds').valueAsNumber;
      await this.request('set_policy',{days,expectedRetention:[policy.days,!!policy.hold],description,keepDescription:true,slow_seconds,repeat_seconds,record_mode:input('record-mode').value,...Object.fromEntries(flags.map(k=>[k,input(k).checked]))});
      this.root.querySelector('[data-description]').textContent=description;
      policy.days=days;policy.hold=input('hold').checked;
      this.status.textContent='Policies saved';this.refresh();
    }));
  }
  updateInbox(feed){
    if(!this.inbox){
      const box=this.inbox=RoomUI.node('section');
      box.innerHTML=`<output aria-live="polite"></output>
        <details><summary>Notifications and privacy</summary>
          <section data-blocked></section>
          <label>Alerts <select><option value="all">All messages</option><option value="mentions">Mentions and keywords</option><option value="mute">Muted</option></select></label>
          <label>Keywords <input data-terms placeholder="Comma-separated" maxlength="250"></label>
          <label>Do not disturb until <input type="datetime-local"></label>
          <label><input type="checkbox"> Include my read position in receipt counts</label>
          <label>Daily quiet hours from <input type="time"></label>
          <label>Until <input type="time"></label>
          <label>Time zone <input placeholder="Europe/London" maxlength="80"></label>
        </details>`;
      this.feed.before(box);
      this.unread=box.querySelector('output');
      const panel=box.querySelector('details'),mode=box.querySelector('select'),[terms,until,receipts,start,end,zone]=box.querySelectorAll('input');
      const bind=p=>{
        start.value=p.quiet_start;end.value=p.quiet_end;
        zone.value=p.quiet_start?p.zone:Intl.DateTimeFormat().resolvedOptions().timeZone;
        mode.value=p.mode;terms.value=p.keywords;receipts.checked=!!p.receipts;
        const date=new Date(p.quiet_until*1000);
        until.value=p.quiet_until?new Date(+date-date.getTimezoneOffset()*60000).toISOString().slice(0,16):'';
      };
      bind(feed.preferences);
      this.bindInbox=bind;
      panel.append(this.button('Save notification settings',async()=>{
        const quiet_until=until.value?Date.parse(until.value)/1000:0;
        await this.request('preferences',{mode:mode.value,keywords:terms.value,receipts:receipts.checked,quiet_start:start.value,quiet_end:end.value,zone:zone.value,quiet_until});
        this.status.textContent='Settings saved';panel.open=false;this.refresh();
      }));
      if('Notification' in window){
        panel.append(this.button('Allow desktop alerts on this device',async()=>{
          const permission=await Notification.requestPermission();
          this.status.textContent='Desktop alerts · '+permission;
        }));
      }
      this.readButton=this.button('Mark through this page as read',async()=>{
        await this.request('mark_read',{cursor:this.visibleEnd});this.refresh();
      });
      box.append(this.readButton);
    }
    if(!this.inbox.querySelector('details').open)this.bindInbox(feed.preferences);
    const blocks=JSON.stringify(feed.blocked);
    if(blocks!==this.blocks){
      this.blocks=blocks;
      const area=this.inbox.querySelector('[data-blocked]');
      area.replaceChildren();
      for(const blocked of feed.blocked){
        area.append(this.button('Unblock '+blocked.name+' · '+blocked.id.slice(0,6),async()=>{
          await this.request('unblock_sender',{id:blocked.id});await this.refresh();
        }));
      }
    }
    const count=feed.unread+' unread';
    if(this.unread.textContent!==count)this.unread.textContent=count;
    this.visibleEnd=feed.rows.at(-1)?.id;
    this.readButton.disabled=!this.visibleEnd||this.visibleEnd<=feed.preferences.cursor||!!this.search.value;
    if(feed.alert&&this.lastAlert!==undefined&&feed.alert>this.lastAlert&&document.hidden&&
          'Notification' in window&&Notification.permission==='granted'){
      try{new Notification('HIGHHX Connect',{body:'New room activity',tag:this.client.room});}catch{}
    }
    this.lastAlert=Math.max(this.lastAlert||0,feed.alert||0);
  }
  async refresh(){
    if(this.closed)return;
    const ticket=this.ticket=crypto.randomUUID();
    clearTimeout(this.timer);
    try{
      const feed=await this.request('feed',{fulltext:this.fulltext,thread:this.thread,query:this.search.value,before:this.before||undefined});
      const rows=feed.rows;
      if(ticket!==this.ticket||this.closed)return;
      if((feed.emojiVersion||'')!==(this.iconVersion||'')){
        const icons=await this.request('emoji_list');
        if(ticket!==this.ticket||this.closed)return;
        this.icons=icons.images;this.iconVersion=icons.version;this.emojiControls();
      }
      this.updateInbox(feed);
      this.huddleState.textContent=feed.directDevices?'Direct call · '+feed.directDevices+' connected device(s)':'';
      const activity=feed.typing?.length?feed.typing.join(', ')+' typing…':'';
      if(this.typing.textContent!==activity)this.typing.textContent=activity;
      const role=this.client.role;
      const signature=JSON.stringify([role,rows,this.before,this.thread,this.iconVersion]);
      if(signature!==this.signature){
        const atEnd=this.feed.scrollTop+this.feed.clientHeight>=this.feed.scrollHeight-10;
        this.signature=signature;
        this.feed.replaceChildren(...rows.map(row=>this.message(row)));
        if(!rows.length)this.feed.textContent='No messages here yet.';
        if(atEnd&&!this.before)this.feed.scrollTop=this.feed.scrollHeight;
        this.pages.replaceChildren();
        if(this.thread)this.pages.append(this.button('Exit thread #'+this.thread,()=>{this.thread=undefined;this.before=null;this.refresh();}));
        if(rows.length===50)this.pages.append(this.button('Older',()=>{this.before=rows[0].id;this.refresh();}));
        if(this.before)this.pages.append(this.button('Latest',()=>{this.before=null;this.refresh();}));
      }
      if(role===this.role&&this.cohost!==this.client.cohost){
        await this.policy();
        this.cohost=this.client.cohost;
      }
      if(role&&role!==this.role){
        this.cohost=this.client.cohost;
        this.stopRecording?.();
        this.actions.replaceChildren();
        this.controls.parentNode.querySelector("[data-agenda]")?.remove();
        this.role=role;
        try{await this.policy();}catch(error){this.role=null;throw error;}
        if(this.closed)return;
        this.agenda();this.focusMeeting();
        this.meetingResources();
        if(role!=='viewer'){
          this.compose();
          if(!this.directPanel)this.directMessages();
        }else if(this.directPanel){this.directPanel.open=false;this.directPanel.remove();this.directPanel=null;}
      }
      if(role&&role!=='viewer'&&this.queue?.length&&!this.sending)await this.drain();
    }catch(error){this.status.textContent=error.message;}
    finally{if(!this.closed&&ticket===this.ticket)this.timer=setTimeout(()=>this.refresh(),2000);}
  }
  compose(){
    this.key=this.client.key()+':chat:'+this.client.actor;
    this.queue=RoomUI.storage(this.key)||[];
    this.input=RoomUI.node('textarea');this.input.rows=2;this.input.maxLength=4000;
    this.input.setAttribute('aria-label','Message');
    const draft=RoomUI.storage(this.key+':draft');
    this.draftVersion=JSON.stringify(draft);
    this.input.value=typeof draft==='string'?draft:draft?.body||'';
    this.formatting();this.emojiPicker();
    const presence=RoomUI.node('input');presence.type='checkbox';presence.checked=RoomUI.storage(this.key+':typing')===true;
    const label=RoomUI.node('label','Share typing activity');label.prepend(presence);this.actions.append(label);
    const announce=active=>this.request('typing',{active}).catch(error=>{this.status.textContent=error.message;});
    presence.onchange=()=>{RoomUI.storage(this.key+':typing',presence.checked);if(!presence.checked)announce(false);};
    this.input.oninput=()=>{
      if(presence.checked&&(!this.input.value||Date.now()>(this.typingAt||0))){
        this.typingAt=this.input.value?Date.now()+2000:0;announce(!!this.input.value);
      }
      try{this.saveDraft();}catch{this.status.textContent='Draft could not be saved.';}};
    this.reply=RoomUI.node('output');this.replyTo(draft?.parent);
    const conflict=this.key+':draft:conflict';
    this.restoreDraft=this.button('Restore alternate draft',()=>{
      const other=RoomUI.storage(conflict);
      if(!other)return;
      if(this.input.value)RoomUI.storage(conflict,{body:this.input.value,parent:this.parent});
      else RoomUI.storage(conflict,null);
      this.input.value=typeof other==='string'?other:other.body;
      this.replyTo(other.parent);this.saveDraft();this.input.focus();
      this.restoreDraft.hidden=!RoomUI.storage(conflict);
    });
    this.restoreDraft.hidden=!RoomUI.storage(conflict);this.actions.append(this.restoreDraft);
    const help=RoomUI.node('details');
    help.append(RoomUI.node('summary','Slash commands'),RoomUI.node('p','/find words · /saved · /pinned · /thread 42 · /huddle · /audio · /video · /leave · /poll Question | Yes | No · // to send a literal slash'));
    this.actions.append(help,this.reply,this.input,this.button('Send',async()=>{
      if(!this.input.value.trim())return;
      const raw=this.input.value;
      if(raw.startsWith('/')&&!raw.startsWith('//')){
        const [cmd,...rest]=raw.trim().split(/\s+/),arg=rest.join(' ');
        if(['/find','/saved','/pinned','/thread'].includes(cmd)){
          if(cmd==='/thread'&&(!Number.isSafeInteger(+arg)||+arg<1))throw Error('Enter a positive thread number.');
          if(cmd==='/find'&&arg.length>200)throw Error('Search is limited to 200 characters.');
          this.thread=cmd==='/thread'?+arg:undefined;
          this.search.value=cmd==='/find'?arg:cmd==='/thread'?'':'is:'+cmd.slice(1);
          this.before=null;await this.refresh();
        }else if(cmd==='/huddle')await this.huddle(false);
        else if(cmd==='/audio'||cmd==='/video'){
          if(this.call)throw Error('Leave the current call first.');
          await this.join(cmd==='/video');
        }else if(cmd==='/leave')this.leave();
        else if(cmd==='/poll'){
          const [body,...choices]=arg.split('|').map(v=>v.trim());
          if(!body||choices.length<2||choices.some(v=>!v))throw Error('Use /poll Question | Yes | No');
          await this.request('poll',{nonce:crypto.randomUUID(),body,choices});await this.refresh();
        }else throw Error('Unknown command. Use // for a literal slash.');
        if(this.input.value===raw){this.input.value='';this.input.oninput();}
        return;
      }
      const parent=this.parent,nonce=crypto.randomUUID();
      await this.queueLock(rows=>this.saveQueue([...rows,{body:raw.startsWith('//')?raw.slice(1):raw,nonce,parent}]));
      if(this.input.value===raw&&this.parent===parent){
        this.input.value='';this.replyTo(null);this.input.oninput();
      }
      await this.drain();this.refresh();
    }));
    const queued=this.button('Review pending sends',async()=>{
      const rows=await this.queueLock(rows=>rows);
      pending.replaceChildren();
      if(!rows.length){this.status.textContent='No pending sends';return;}
      for(const item of rows){
        const row=RoomUI.node('p',(item.parent?'Reply to #'+item.parent+' · ':'')+item.body);
        row.append(this.button('Cancel pending send',async()=>{
          if(!confirm('Remove from this device? This cannot recall a message already in transit.'))return;
          await this.queueLock(rows=>this.saveQueue(rows.filter(r=>r.nonce!==item.nonce)));
          row.remove();this.retryAfter=0;
        }));
        pending.append(row);
      }
    });
    const pending=RoomUI.node('section');
    this.queueCount=RoomUI.node('output',this.queue.length?this.queue.length+' pending':'');
    this.actions.append(queued,this.queueCount,this.button('Retry now',()=>{
      this.retryAfter=0;return this.drain();
    }),pending);
    this.scheduledPanel();
    this.postTools();
  }
  scheduledPanel(){
    const panel=RoomUI.node('details'),date=RoomUI.node('input'),list=RoomUI.node('section');
    const feedback=RoomUI.node('output'),history=RoomUI.node('section');
    const key=this.key+':schedule-attempt';
    let version=0,timer,last,editing=false;
    const localTime=seconds=>{
      const value=new Date(seconds*1000);
      return new Date(value.getTime()-value.getTimezoneOffset()*60000).toISOString().slice(0,19);
    };
    const readTime=input=>{
      const due=Date.parse(input.value)/1000;
      if(!Number.isSafeInteger(due)||localTime(due).slice(0,input.value.length)!==input.value)
        throw Error('Choose a valid local date and time.');
      return due;
    };
    date.type='datetime-local';date.setAttribute('aria-label','Send at local time');
    const render=({pending,recent})=>{
      list.replaceChildren();history.replaceChildren();
      if(!pending.length)list.textContent='No scheduled posts.';
      for(const post of pending){
        const row=RoomUI.node('article'),label=RoomUI.node('p',
          '#'+post.id+' · '+new Date(post.due*1000).toLocaleString()+
          (post.retry_after?' · deferred until '+new Date(post.retry_after*1000).toLocaleString():''));
        const ref={id:post.id,revision:post.revision};
        row.append(label,RoomUI.node('p',post.body),this.button('Edit or reschedule',()=>{
          if(editing)throw Error('Finish the current edit first.');
          editing=true;
          const text=RoomUI.node('textarea'),when=RoomUI.node('input');
          text.maxLength=4000;text.value=post.body;text.setAttribute('aria-label','Scheduled message');
          when.type='datetime-local';when.step='1';when.value=localTime(post.due);
          when.setAttribute('aria-label','Revised local send time');
          const finish=()=>{editing=false;last=null;return load();};
          row.replaceChildren(label,text,when,this.button('Save scheduled changes',async()=>{
            await this.request('reschedule',{...ref,body:text.value,due:readTime(when)});
            await finish();
          }),this.button('Discard changes',finish));text.focus();
        }),this.button('Cancel scheduled post',async()=>{
          if(editing)throw Error('Finish the current edit first.');
          if(!confirm('Cancel scheduled post #'+post.id+'?'))return;
          await this.request('unschedule',ref);await load();
        }));
        list.append(row);
      }
      if(recent.length)history.append(RoomUI.node('h4','Recent outcomes · up to 30 days'));
      for(const item of recent){
        const line=RoomUI.node('p','#'+item.post+' · '+item.result+' · '+new Date(item.processed*1000).toLocaleString());
        if(item.message)line.append(this.button('Open thread #'+item.message,()=>{
          this.thread=item.message;this.search.value='';this.fulltext='';this.before=null;return this.refresh();
        }));
        history.append(line);
      }
    };
    const load=async()=>{
      clearTimeout(timer);
      const ticket=++version;
      if(this.closed||!panel.open||!panel.isConnected)return;
      try{
        const data=await this.request('scheduled',{receipts:true});
        if(this.closed||version!==ticket||!panel.open)return;
        const attempt=RoomUI.storage(key);
        if(attempt&&[...data.pending,...data.recent].some(p=>p.nonce===attempt.nonce)){
          if(!date.value)date.value=localTime(attempt.due);feedback.textContent='Previous request received. Check the list before scheduling again.';
        }else if(attempt){
          feedback.textContent='Last schedule request unconfirmed. Retry the same message and time or check recent outcomes.';
          if(!date.value)date.value=localTime(attempt.due);
        }
        const signature=JSON.stringify(data);
        if(last!==signature&&!editing){render(data);last=signature;}
      }catch(error){feedback.textContent=error.message;}
      finally{
        if(!this.closed&&ticket===version&&panel.open&&panel.isConnected)timer=setTimeout(load,7000);
      }
    };
    panel.append(RoomUI.node('summary','Scheduled messages'),date,this.button('Schedule message',async()=>{
      if(this.parent)throw Error('Scheduling is available for top-level messages.');
      const body=this.input.value,due=readTime(date);
      if(!body.trim())throw Error('Enter a message first.');
      let attempt=RoomUI.storage(key);
      if(!attempt||attempt.body!==body||attempt.due!==due){
        if(attempt&&!confirm('Previous request unconfirmed. Submit a different scheduled post?'))return;
        attempt={body,due,nonce:crypto.randomUUID()};
        RoomUI.storage(key,attempt);
      }
      const result=await this.request('schedule_post',attempt);
      if(RoomUI.storage(key)?.nonce===attempt.nonce)RoomUI.storage(key,null);
      feedback.textContent='#'+result.id+' · '+(result.result||'Scheduled');
      if(this.input.value===body){this.input.value='';this.input.oninput();}
      await load();
    }),this.button('Refresh scheduled messages',load),feedback,list,history);
    panel.ontoggle=load;
    this.actions.append(panel);
  }
  meetingResources(){
    this.resourcePanel?.remove();
    const panel=this.resourcePanel=RoomUI.node('details');
    this.controls.after(panel);
    const editor=this.client.editor;
    panel.append(RoomUI.node('summary','Meeting notes and files'),
      RoomUI.node('p','Shared with all room members, including people outside the call.'),
      this.button('Open shared document',()=>{editor.scrollIntoView({block:'center'});editor.focus();}),
      this.button('Download Markdown',()=>RoomUI.download(editor.value,'meeting-notes.md')));
    if(this.client.canEdit()){
      const draft=RoomUI.node('textarea'),kind=RoomUI.node('select');
      kind.setAttribute('aria-label','Entry type');
      for(const label of ['Note','Decision','Action'])kind.add(new Option(label,label));
      draft.setAttribute('aria-label','Meeting entry');draft.rows=3;
      panel.append(kind,draft,this.button('Append to shared Markdown',()=>{
        if(editor.readOnly||!this.client.canEdit()||this.client.stalled)throw Error('Resolve document synchronization before adding notes.');
        const text=draft.value.trim();
        if(!text)throw Error('Enter a note.');
        const item=kind.value+': '+text.replace(/\n/g,'\n  ')+' · '+new Date().toISOString();
        editor.setRangeText((editor.value?'\n\n':'')+item+'\n',editor.value.length,editor.value.length,'end');
        this.client.changed();draft.value='';
        this.client.status('Meeting entry added to the shared draft.');
      }));
    }
    const query=RoomUI.node('input'),rows=RoomUI.node('section');
    query.type='search';query.maxLength=150;query.placeholder='File name';query.setAttribute('aria-label','Room file name');
    let before,generation=0;
    const more=this.button('Older files',()=>search(true));
    more.hidden=true;
    const search=async append=>{
      const ticket=++generation;
      const page=await this.request('room_files_search',append?{before,query:query.value}:{query:query.value});
      if(this.closed||ticket!==generation)return;
      if(!append)rows.replaceChildren();
      if(!page.items.length&&!append)rows.textContent='No matching room files.';
      for(const item of page.items){
        const row=RoomUI.node('div',item.sender+' · '+new Date(item.sent*1000).toLocaleString()+' ');
        this.showExtras(row,{id:item.id,attachment:item});rows.append(row);
      }
      before=page.before;more.hidden=!before;
    };
    query.oninput=()=>{generation++;more.hidden=true;rows.replaceChildren();};
    const find=this.button('Search room files',()=>search(false));
    query.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();find.click();}};
    panel.append(query,find);
    if(this.role!=='viewer')panel.append(this.button('Share files in conversation',()=>{
      const field=this.fileDrop?.querySelector('input');
      if(!field?.isConnected)throw Error('File sharing is currently unavailable.');
      field.scrollIntoView({block:'center'});field.focus();field.click();
    }));
    panel.append(rows,more);
  }
  async fileDigest(blob){
    if(!crypto.subtle)throw Error('Open the room over HTTPS or localhost for file integrity checks.');
    const hash=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer());
    return Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,'0')).join('');
  }
  async downloadFile({id,attachment}){
    let offset=0,digest;
    const parts=[];
    while(offset<attachment.bytes){
      if(this.closed)throw Error('Channel closed.');
      const file=await this.request('download_part',{id,offset});
      if(file.name!==attachment.name||file.size!==attachment.bytes||(offset&&digest!==file.digest))
        throw Error('Attachment changed during download.');
      const bytes=Uint8Array.from(atob(file.content),c=>c.charCodeAt(0));
      if(!bytes.length||offset+bytes.length>file.size)throw Error('Invalid download length.');
      digest=file.digest;parts.push(bytes);offset+=bytes.length;
      this.status.textContent='Downloading '+Math.floor(100*offset/file.size)+'%';
    }
    const blob=new Blob(parts,{type:'application/octet-stream'});
    if(digest&&await this.fileDigest(blob)!==digest)throw Error('Download integrity check failed.');
    this.status.textContent=digest?'File integrity verified':'Downloaded legacy attachment';
    return blob;
  }
  postTools(){
    const attachment=RoomUI.node('input');attachment.type='file';attachment.multiple=true;
    attachment.setAttribute('aria-label','Room attachments up to 16 MiB each');
    const progress=RoomUI.node('progress'),feedback=RoomUI.node('output');
    progress.hidden=true;progress.setAttribute('aria-label','Upload progress');
    let current;
    const cancel=this.button('Cancel upload',async()=>{
      const job=current;
      if(!job)return;
      job.cancelled=true;
      const result=await this.request('upload_cancel',{nonce:job.nonce});
      if(result.cancelled)RoomUI.storage(job.key,null);
      feedback.textContent=result.cancelled?'Upload cancelled':'Upload stopped. Check the conversation for completed posts.';
    });
    cancel.hidden=true;
    const post=async file=>{
      if(current)throw Error('Wait for the current upload.');
      if(!file||!file.size||file.size>16777216)throw Error('Choose a file up to 16 MiB.');
      const job=current={parent:this.parent};
      try{
        const digest=await this.fileDigest(file);
        const key=job.key=this.key+':upload:'+digest+':'+encodeURIComponent(file.name);
        const saved=RoomUI.storage(key);
        const nonce=job.nonce=saved?.nonce||crypto.randomUUID();
        if(saved)job.parent=saved.parent;
        RoomUI.storage(key,{nonce,parent:job.parent});
        progress.max=file.size;progress.value=0;progress.hidden=false;cancel.hidden=false;
        if(this.closed)return;
        const start=await this.request('upload_start',{nonce,name:file.name,size:file.size,digest});
        let offset=start.offset;
        while(!start.id&&offset<file.size){
          if(this.closed||job.cancelled)throw Error('Upload stopped.');
          progress.value=offset;feedback.textContent=file.name+' · '+Math.floor(offset*100/file.size)+'%';
          const bytes=new Uint8Array(await file.slice(offset,offset+start.chunk).arrayBuffer());
          let binary='';
          for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
          const part=await this.request('upload_part',{nonce,offset,content:btoa(binary)});
          if(part.offset<=offset||part.offset>file.size)throw Error('Unexpected upload position.');
          offset=part.offset;
        }
        if(this.closed||job.cancelled)throw Error('Upload stopped.');
        const result=start.id?start:await this.request('upload_finish',{nonce,digest,parent:job.parent});
        RoomUI.storage(key,null);feedback.textContent=file.name+' posted as #'+result.id;
        this.refresh();
      }catch(error){
        if(!job.cancelled)feedback.textContent='Select the same file to retry. Unfinished uploads expire after one hour.';
        throw error;
      }finally{
        current=null;progress.hidden=true;cancel.hidden=true;
      }
    };
    const upload=async files=>{
      if(!files.length)throw Error('Choose one or more files.');
      for(const file of files){
        if(this.closed)return;
        await post(file);
      }
    };
    const drop=this.fileDrop=RoomUI.node('fieldset');
    drop.append(RoomUI.node('legend','Drop files here · 16 MiB each'),attachment,this.button('Send file',async()=>{
      const files=Array.from(attachment.files);
      attachment.value='';
      await upload(files);
    }),progress,cancel,feedback);
    drop.ondragover=e=>e.preventDefault();
    drop.ondrop=e=>{
      e.preventDefault();e.stopPropagation();
      const files=Array.from(e.dataTransfer.files);
      if(files.length&&confirm('Send '+files.length+' file(s) to this conversation?'))
        upload(files).catch(error=>this.status.textContent=error.message);
    };
    const options=RoomUI.node('textarea'),question=RoomUI.node('input'),poll=RoomUI.node('details');
    options.setAttribute('aria-label','Poll choices');options.placeholder='One choice per line';
    question.setAttribute('aria-label','Poll question');question.placeholder='Question';
    poll.append(RoomUI.node('summary','New poll'),question,options,this.button('Publish poll',async()=>{
      await this.request('poll',{nonce:crypto.randomUUID(),body:question.value,choices:options.value.split('\n').filter(v=>v.trim())});
      options.value=question.value='';poll.open=false;this.refresh();
    }));
    this.actions.append(poll,drop);
    if(!window.MediaRecorder||!navigator.mediaDevices?.getUserMedia)return;
    const recording=RoomUI.node('div');
    const start=this.button('Record voice message',async()=>{
      const stream=await navigator.mediaDevices.getUserMedia({audio:true});
      if(this.closed){stream.getTracks().forEach(t=>t.stop());return;}
      const chunks=[];
      let recorder;
      try{recorder=new MediaRecorder(stream,{audioBitsPerSecond:48000});recorder.start();}
      catch(error){stream.getTracks().forEach(t=>t.stop());throw error;}
      const stop=()=>{
        if(recorder.state!=='inactive')recorder.stop();
        stream.getTracks().forEach(t=>t.stop());
      };
      this.stopRecording=stop;
      const timer=setTimeout(stop,60000);
      recorder.ondataavailable=e=>chunks.push(e.data);
      recorder.onstop=()=>{
        clearTimeout(timer);stream.getTracks().forEach(t=>t.stop());this.stopRecording=null;
        if(this.closed)return;
        const ext=recorder.mimeType.includes('mp4')?'m4a':recorder.mimeType.includes('ogg')?'ogg':'webm';
        const file=new File(chunks,'voice.'+ext,{type:recorder.mimeType});
        const player=RoomUI.node('audio');player.controls=true;
        this.recordURL=URL.createObjectURL(file);player.src=this.recordURL;
        const reset=()=>{player.pause();URL.revokeObjectURL(this.recordURL);recording.replaceChildren(start);};
        recording.replaceChildren(player,this.button('Send recording',async()=>{await post(file);reset();}),this.button('Discard recording',reset));
      };
      recording.replaceChildren(this.button('Stop recording (60 seconds maximum)',stop));
    });
    recording.append(start);this.actions.append(recording);
  }
  showExtras(box,row){
    const id=row.id;
    if(row.attachment){
      const {name,bytes}=row.attachment;
      box.append(this.button('Download '+name+' · '+Math.ceil(bytes/1000)+' KB',async()=>{
        const blob=await this.downloadFile(row);
        if(!this.closed)RoomUI.download(blob,name,'application/octet-stream');
      }));
      const ext=name.split('.').pop().toLowerCase();
      const kind=['jpg','jpeg','png','webp','gif','avif','bmp'].includes(ext)?'img':
        ['wav','mp3','ogg','m4a','flac','opus'].includes(ext)||name==='voice.webm'?'audio':
        ['mp4','webm','mov','ogv'].includes(ext)?'video':null;
      if(kind){
        const container=RoomUI.node('div');
        const preview=this.button('Preview',async()=>{
          if(container.firstChild){
            container.replaceChildren();preview.textContent='Preview';return;
          }
          const blob=await this.downloadFile(row);
          if(!container.isConnected)return;
          const media=RoomUI.node(kind);
          const type=(kind==='img'?'image':kind)+'/'+({jpg:'jpeg',mp3:'mpeg',m4a:'mp4',mov:'quicktime',ogv:'ogg',opus:'ogg'}[ext]||ext);
          media.alt=name;media.controls=true;media.width=320;media.style.maxWidth='100%';
          media.setAttribute('aria-label',name);
          media.onerror=()=>{container.textContent='Cannot preview this format in this browser. Download the file to open it locally.';};
          const reader=new FileReader();
          reader.onload=()=>{if(media.isConnected)media.src=reader.result;};
          reader.onerror=()=>{container.textContent='Unable to open this file.';};
          container.append(media);reader.readAsDataURL(blob.slice(0,blob.size,type));
          preview.textContent='Close preview';
        });
        box.append(preview,container);
      }
    }
    if(!row.poll)return;
    const poll=row.poll;
    const total=poll.counts.reduce((a,b)=>a+b,0);
    box.append(RoomUI.node('p',total+' votes · individual selections private'));
    if(!poll.closed&&poll.selected!==null)box.append(this.button('Withdraw vote',async()=>{
      await this.request('withdraw_vote',{id});await this.refresh();
    }));
    poll.choices.forEach((choice,index)=>{
      const vote=this.button(choice+' · '+poll.counts[index],async()=>{
        await this.request('vote',{id,choice:index});this.refresh();
      });
      vote.disabled=!!poll.closed;vote.setAttribute('aria-pressed',String(index===poll.selected));
      const bar=RoomUI.node('progress');bar.max=total||1;bar.value=poll.counts[index];
      bar.setAttribute('aria-label',choice+' votes');box.append(vote,bar);
    });
    if(poll.closed)box.append(RoomUI.node('small','Poll closed'));
    else if(row.mine||['owner','admin'].includes(this.client.role))box.append(this.button('Close poll',async()=>{
      await this.request('close_poll',{id});this.refresh();
    }));
  }
  queueLock(callback){
    const key=this.key;
    const run=()=>{
      if(this.closed||key!==this.key)throw Error('Room changed. Reopen the original conversation.');
      const saved=localStorage.getItem(key);
      const rows=saved===null?[]:JSON.parse(saved);
      if(!Array.isArray(rows)||rows.some(r=>!r||typeof r.body!=='string'||typeof r.nonce!=='string'))
        throw Error('Cannot read the pending queue. Local data retained.');
      this.queue=rows;
      return callback(rows);
    };
    return navigator.locks?navigator.locks.request(key+':mutate',run):run();
  }
  saveQueue(rows){
    RoomUI.storage(this.key,rows);
    this.queue=rows;
    this.queueCount.textContent=rows.length?rows.length+' pending':'';
  }
  saveDraft(){
    const key=this.key+':draft';
    const value=this.input.value?{body:this.input.value,parent:this.parent||null}:null;
    const current=RoomUI.storage(key);
    if(current&&JSON.stringify(current)!==this.draftVersion){
      RoomUI.storage(key+':conflict',current);
      this.restoreDraft.hidden=false;
    }
    RoomUI.storage(key,value);
    this.draftVersion=JSON.stringify(value);
  }
  replyTo(id){
    this.parent=id||null;
    this.reply.replaceChildren();
    if(id)this.reply.append('Reply to #'+id,this.button('Cancel reply',()=>{
      this.replyTo(null);this.saveDraft();
    }));
  }
  async drain(){
    if(this.closed||this.sending||this.retryAfter>Date.now())return;
    this.sending=true;
    const key=this.key;
    const send=async()=>{
      while(!this.closed&&key===this.key){
        const item=await this.queueLock(rows=>rows[0]);
        if(!item||this.closed)return;
        await this.request('send',{body:item.body,parent:item.parent,nonce:item.nonce});
        if(this.closed||key!==this.key)return;
        await this.queueLock(rows=>this.saveQueue(rows.filter(row=>row.nonce!==item.nonce)));
        this.failures=0;this.retryAfter=0;
        this.status.textContent='Sent';
      }
    };
    try{
      if(navigator.locks)await navigator.locks.request(key+':send',{ifAvailable:true},lock=>lock&&send());
      else await send();
    }catch(error){
      const seconds=error.message.match(/Room posting limit.*Retry in (\d+) seconds/);
      this.failures=Math.min(6,(this.failures||0)+1);
      const delay=seconds?Number(seconds[1]):Math.min(60,2**this.failures)+Math.random();
      this.retryAfter=Date.now()+1000*delay;
      this.status.textContent=error.message+' · retained locally, retry in '+Math.ceil(delay)+'s';
    }finally{this.sending=false;}
  }
  reportButton(fields){
    return this.button('Report',async()=>{
      const reason=prompt('Describe the incident to the workspace owner. Your membership ID is included. Do not enter secrets.');
      if(!reason?.trim())return;
      const result=await this.request('report_abuse',{...fields,reason});
      this.status.textContent='Private report sent to the owner · '+result.id.slice(0,10);
    });
  }
  emojiImage(code){
    const image=RoomUI.node('img');
    image.width=24;image.height=24;image.alt=code;image.title=code;
    image.src='data:image/png;base64,'+this.icons[code];return image;
  }
  emojiControls(){
    if(!this.emojiBox)return;
    const box=this.emojiBox;
    box.replaceChildren();
    for(const code of Object.keys(this.icons||{})){
      const insert=this.button(code,()=>{
        const input=this.input;
        if(input.value.length+code.length>input.maxLength)throw Error('Message too long.');
        input.setRangeText(code,input.selectionStart,input.selectionEnd,'end');
        input.focus();input.oninput();
      });
      insert.prepend(this.emojiImage(code));box.append(insert);
      if(this.role==='owner')box.append(this.button('Remove '+code,async()=>{
        if(!confirm('Remove '+code+' and its reactions? Existing messages keep the shortcode.'))return;
        await this.request('emoji_remove',{code});await this.refresh();
      }));
    }
    if(!box.children.length)box.textContent='No room emoji yet.';
  }
  emojiPicker(){
    const panel=RoomUI.node('details');
    this.emojiBox=RoomUI.node('section');
    panel.append(RoomUI.node('summary','Room emoji'),this.emojiBox);
    if(this.role==='owner'){
      const name=RoomUI.node('input'),file=RoomUI.node('input');
      name.placeholder='Shortcode without colons';name.maxLength=24;name.setAttribute('aria-label','Emoji name');
      file.type='file';file.accept='image/png,image/jpeg,image/webp';file.setAttribute('aria-label','Emoji image');
      panel.append(name,file,this.button('Add room emoji',async()=>{
        const image=file.files[0];
        if(!image||image.size>262144)throw Error('Choose an image up to 256 KiB.');
        const data=new Uint8Array(await image.arrayBuffer());let binary='';
        for(let i=0;i<data.length;i+=8192)binary+=String.fromCharCode(...data.subarray(i,i+8192));
        await this.request('emoji_add',{code:':'+name.value.trim().toLowerCase()+':',content:btoa(binary)});
        name.value=file.value='';await this.refresh();
      }));
    }
    this.actions.append(panel);this.emojiControls();
  }
  formatted(body){
    const block=RoomUI.node('div');
    block.style.whiteSpace='pre-wrap';block.style.overflowWrap='anywhere';
    const parts=body.split(/(\x60{3}[\s\S]*?\x60{3})/g);
    for(const part of parts){
      if(part.startsWith('\x60\x60\x60')){
        const code=RoomUI.node('code'),pre=RoomUI.node('pre');
        const src=part.slice(3,-3).replace(/^[\w+-]*\n/,'');
        for(const token of src.split(/("[^"\n]*"|'[^'\n]*'|\b(?:function|def|var|let|class|const|return|from|import|for|while|in|if|else|async|await|try|except|catch|new|true|false|null|None|True|False)\b|\b\d+\b)/g).entries()){
          const [i,value]=token;
          if(i%2){
            const tag=RoomUI.node('strong',value);tag.style.color=/^["']/.test(value)?'var(--green,teal)':'var(--accent,royalblue)';code.append(tag);
          }else code.append(value);
        }
        pre.style.overflow='auto';pre.append(code);block.append(pre);continue;
      }
      for(const line of part.split(/(\n)/)){
        const quote=line.startsWith('> '),target=quote?RoomUI.node('blockquote'):block;
        for(const item of (quote?line.slice(2):line).split(/(\*\*[^*\n]+\*\*|~~[^~\n]+~~|\x60[^\x60\n]+\x60|\*[^*\n]+\*|https?:\/\/[^\s<>"]+|@[\p{L}\p{N}_.-]+)/gu)){
          if(/^https?:\/\//.test(item)){
            try{
              const url=new URL(item);
              if(!url.username&&!url.password){
                const link=RoomUI.node('a',item);link.href=url.href;link.rel='noopener noreferrer';link.target='_blank';
                link.title=url.hostname;target.append(link);continue;
              }
            }catch{}
          }
          const style=item.startsWith('**')&&item.endsWith('**')&&item.length>4?'strong':
            item.startsWith('~~')&&item.endsWith('~~')&&item.length>4?'del':
            /^\*[^*]+\*$/.test(item)?'em':/^\x60.+\x60$/.test(item)?'code':item.startsWith('@')?'mark':null;
          const n=style==='strong'||style==='del'?2:1;
          if(style)target.append(RoomUI.node(style,style==='mark'?item:item.slice(n,-n)));
          else for(const chunk of item.split(/(:[a-z0-9_]{1,24}:)/g))target.append(this.icons?.[chunk]&&Object.hasOwn(this.icons,chunk)?this.emojiImage(chunk):chunk);
        }
        if(quote)block.append(target);
      }
    }
    return block;
  }
  formatting(){
    const tools=RoomUI.node('details');tools.append(RoomUI.node('summary','Format message'));
    for(const [label,left,right=left] of [['Bold','**'],['Italic','*'],['Strike','~~'],['Inline code','\x60'],['Code block','\x60\x60\x60\n','\n\x60\x60\x60'],['Quote','> ','']]){
      tools.append(this.button(label,()=>{
        const input=this.input,a=input.selectionStart,b=input.selectionEnd;
        if(input.value.length+left.length+right.length>input.maxLength)throw Error('Message too long.');
        input.setRangeText(left+input.value.slice(a,b)+right,a,b);
        input.focus();input.setSelectionRange(a+left.length,b+left.length);input.oninput();
      }));
    }
    const preview=RoomUI.node('section');
    tools.append(this.button('Preview message',()=>preview.replaceChildren(this.formatted(this.input.value))),preview);
    this.actions.append(tools);
  }
  message(row){
    const {id,revision,body}=row,box=RoomUI.node('article');
    const admin=['admin','owner'].includes(this.client.role);
    box.append(RoomUI.node('strong',(row.pinned?'Pinned · ':'')+row.name+' #'+id+(row.parent?' ↳ #'+row.parent:'')+' · '+new Date(row.sent*1000).toLocaleString()),this.formatted(body||'Message deleted'));
    if(body)box.append(this.button('View thread',()=>{this.thread=id;this.before=null;this.search.value='';this.refresh();}));
    if(body&&row.seen)box.append(RoomUI.node('small','Read by '+row.seen));
    if(body)this.showExtras(box,row);
    for(const raw of new Set((body?.match(/https?:\/\/[^\s<>"']+/g)||[]).slice(0,5))){
      const url=raw.replace(/[.,;:!?)]+$/,'');
      let address;
      try{address=new URL(url);}catch{continue;}
      if(address.username||address.password||url.length>4096)continue;
      const card=RoomUI.node('div');
      const load=this.button('Preview '+address.hostname,async()=>{
        if(!confirm('Fetch this page on the room server? The website can see the server address and the full URL you request.'))return;
        const info=await this.request('preview_message_link',{id,url});
        if(!box.isConnected)return;
        card.replaceChildren(RoomUI.node('strong',info.title||info.site),RoomUI.node('small',' · '+info.site),
          RoomUI.node('p',info.description),this.button('Hide preview',()=>card.replaceChildren(load)));
      });
      card.append(load);box.append(card);
    }
    if(body&&!row.mine&&row.reportable){
      box.append(this.reportButton({kind:'message',id}));
      if(this.client.role!=='owner')box.append(this.button('Block sender',async()=>{
        if(!confirm('Hide messages and chat files from '+row.name+' in this room? Calls and shared documents remain visible. Undo in Notifications and privacy.'))return;
        await this.request('block_sender',{id});
        this.before=null;this.parent=null;this.reply?.replaceChildren();
        await this.refresh();
      }));
    }
    if(!body||!this.client.role||this.client.role==='viewer')return box;
    const reactions=RoomUI.node('details');
    reactions.append(RoomUI.node('summary',Object.entries(row.marks).filter(([k])=>k!=='save').map(([k,v])=>k+' '+v[0]).join(' ')||'React'));
    for(const mark of ['save','👍','❤️','🎉','👀','✅',...Object.keys(this.icons||{})]){
      const active=!!row.marks[mark]?.[1];
      const button=this.button(mark==='save'?(active?'Unsave':'Save message'):mark,async()=>{
        await this.request('mark',{id,revision,mark,enabled:!active});this.refresh();
      });
      if(this.icons?.[mark])button.prepend(this.emojiImage(mark));
      button.setAttribute('aria-pressed',String(active));
      (mark==='save'?box:reactions).append(button);
    }
    box.append(reactions);
    const update=async(action,value)=>{await this.request(action,{id,revision,body:value});this.refresh();};
    if(this.client.canEdit()&&body)box.append(this.button('Append to shared document',()=>{
      const editor=this.client.editor;
      if(this.closed||editor.readOnly||!this.client.canEdit())throw Error('Document editing unavailable.');
      const quote='\n\nMessage #'+id+'\n'+body.split(/\r\n?|\n/).map(line=>'> '+line).join('\n')+'\n';
      if(editor.maxLength>=0&&editor.value.length+quote.length>editor.maxLength)throw Error('Document length limit reached.');
      if(!confirm('Append this message to the shared document for all room members?'))return;
      editor.setRangeText(quote,editor.value.length,editor.value.length,'end');
      this.client.changed();editor.focus();editor.scrollTop=editor.scrollHeight;
    }));
    box.append(this.button('Forward text',()=>{
      const quote='Forwarded from '+row.name+' (#'+id+')\n'+body;
      if(quote.length>4000)throw Error('Forwarded text exceeds the message limit.');
      if(this.input.value&&!confirm('Replace current draft?'))return;
      this.parent=null;this.reply.replaceChildren();this.input.value=quote;this.input.oninput();this.input.focus();
    }));
    box.append(this.button('Reply',()=>{
      this.replyTo(id);this.saveDraft();this.input.focus();
    }));
    if(row.mine&&!row.poll)box.append(this.button('Edit',()=>{const value=prompt('Edit message',body);if(value)return update('edit_message',value);}));
    if(row.mine||admin)box.append(this.button('Delete',()=>confirm('Delete this message?')&&update('delete_message')));
    if(admin)box.append(this.button(row.pinned?'Unpin':'Pin',()=>update('pin')));
    if(this.client.role==='owner'){
      box.append(this.button('Create task',async()=>{
        const projects=(await api('/api/projects',{action:'list'})).projects;
        if(!projects.length)throw Error('Create a project first.');
        const choice=prompt('Project number\n'+projects.map(p=>p.id+' · '+p.name).join('\n'),this.client.projectId||projects[0].id);
        if(!choice)return;
        const assignee=prompt('Assignee (optional)','');
        if(assignee===null)return;
        const result=await this.request('to_task',{id,revision,project:Number(choice),assignee});
        this.status.textContent=(result.created?'Created task #':'Already linked to task #')+result.id;
      }),this.button('Save note',async()=>{
        const note=await api('/api/new_note',{folder:'Inbox'});
        await api('/api/save',{path:note.path,content:'Connect message '+id+'\n\n'+body.split('\n').map(line=>'> '+line).join('\n')+'\n'});
        await loadTree();this.status.textContent='Saved to Inbox';
      }));
    }
    return box;
  }
  async cameraEffect(stream,mode,file){
    const original=stream.getVideoTracks()[0];
    const video=RoomUI.node('video'),canvas=RoomUI.node('canvas');
    video.srcObject=new MediaStream([original]);video.muted=true;video.playsInline=true;
    let image,timer,track;
    const dispose=()=>{clearInterval(timer);track?.stop();video.pause();video.srcObject=null;image?.close();};
    try{
      if(mode==='key'){
        if(!file||!['image/png','image/jpeg','image/webp'].includes(file.type)||file.size>8388608)
          throw Error('Choose a PNG, WebP or JPEG background up to 8 MiB.');
        image=await createImageBitmap(file,{resizeWidth:960,resizeHeight:540});
      }
      await video.play();
      canvas.width=960;canvas.height=540;
      const ctx=canvas.getContext('2d',{willReadFrequently:mode==='key'});
      if(mode==='blur'&&!('filter' in ctx))throw Error('Canvas blur unavailable on this device.');
      let background;
      if(image){ctx.drawImage(image,0,0,960,540);background=ctx.getImageData(0,0,960,540).data;}
      const render=()=>{
        if(!original.enabled||original.readyState!=='live'){ctx.fillStyle='black';ctx.fillRect(0,0,960,540);return;}
        if(mode==='blur'){
          ctx.save();ctx.filter='blur(18px)';ctx.drawImage(video,-36,-36,1032,612);ctx.restore();
          ctx.save();ctx.beginPath();ctx.ellipse(480,325,222,298,0,0,2*Math.PI);ctx.clip();
          ctx.drawImage(video,0,0,960,540);ctx.restore();
        }else{
          ctx.drawImage(video,0,0,960,540);
          const frame=ctx.getImageData(0,0,960,540),pixels=frame.data;
          for(let i=0;i<pixels.length;i+=4){
            const strength=Math.min(1,(pixels[i+1]-Math.max(pixels[i],pixels[i+2])-12)/60);
            if(strength<=0)continue;
            for(let c=i;c<i+3;c++)pixels[c]+=strength*(background[c]-pixels[c]);
          }
          ctx.putImageData(frame,0,0);
        }
      };
      render();timer=setInterval(render,66);track=canvas.captureStream(15).getVideoTracks()[0];
      return {track,dispose};
    }catch(error){dispose();throw error;}
  }
  stopCameraPreview(){
    this.previewSession=null;
    this.localEffect?.dispose();this.localEffect=null;
    this.localPreview?.getTracks().forEach(t=>t.stop());this.localPreview=null;
    this.cameraView?.remove();this.cameraView=null;
  }
  idle(){
    this.controls.replaceChildren(this.button('Join video call',()=>this.join(true)),this.button('Join audio call',()=>this.join(false)),this.button('Audio only · no incoming video',()=>this.join(false,true)));
    const mode=RoomUI.node('select'),file=RoomUI.node('input');
    mode.setAttribute('aria-label','Camera appearance');mode.add(new Option('Original camera',''));
    file.type='file';file.accept='image/png,image/jpeg,image/webp';file.hidden=true;file.setAttribute('aria-label','Green screen background');
    if(HTMLCanvasElement.prototype.captureStream){
      mode.add(new Option('Blur outside center oval','blur'));
      if(window.createImageBitmap)mode.add(new Option('Green screen replacement','key'));
    }
    const preview=this.button('Preview camera',async()=>{
      if(this.localPreview){reset();return;}
      const session=this.previewSession={};
      const stream=await navigator.mediaDevices.getUserMedia({video:{width:{ideal:1280},height:{ideal:720}},audio:false});
      if(this.closed||this.previewSession!==session||this.call){stream.getTracks().forEach(t=>t.stop());return;}
      this.localPreview=stream;
      try{
        const effect=mode.value?await this.cameraEffect(stream,mode.value,file.files[0]):null;
        if(this.previewSession!==session){effect?.dispose();return;}
        this.localEffect=effect;
        const video=this.cameraView=RoomUI.node('video');
        video.muted=true;video.playsInline=true;video.autoplay=true;video.width=320;
        video.srcObject=effect?new MediaStream([effect.track]):stream;
        this.video.append(video);preview.textContent='Stop preview';
      }catch(error){if(this.previewSession===session)reset();throw error;}
    });
    const reset=()=>{this.stopCameraPreview();preview.textContent='Preview camera';};
    mode.onchange=()=>{reset();file.hidden=mode.value!=='key';};file.onchange=reset;
    this.cameraChoice=()=>({mode:mode.value,file:file.files[0]});
    this.controls.append(mode,file,preview,RoomUI.node('small','Effects are for direct calls. Center blur keeps a fixed oval clear and may reveal background details.'));
  }
  endCapture(call){
    clearTimeout(call.lease);
    if(call.capture){
      call.capture();
      call.capture=null;
    }
  }
  captureMeeting(call,mode,state){
    const spans=[], taps=new Map(), last=new Map();
    let origin,overflow=false;
    const sample=new Float32Array(2048);
    const observe=(track,slot,now)=>{
      const meter=taps.get(track);
      meter.getFloatTimeDomainData(sample);
      let power=0;
      for(const value of sample)power+=value*value;
      if(power/sample.length<0.015**2)return;
      const prev=last.get(slot);
      if(prev && now-prev[2]<=200)prev[2]=now+1;
      else if(spans.length<30000){
        const span=[slot,Math.max(0,now-50),now+1];
        spans.push(span);last.set(slot,span);
      }else overflow=true;
    };
    const context=call.audioContext;
    if(context?.state!=='running')throw Error('Audio unavailable. Request recording again.');
    const mixed=context.createMediaStreamDestination(),output=mixed.stream;
    const canvas=RoomUI.node('canvas');
    canvas.width=1280;canvas.height=720;
    const paint=canvas.getContext('2d'),sources=new Map(),chunks=[];
    let timer,recorder,size=0;
    const draw=()=>{
      const inputs=[call.stream,...Array.from(call.links.values(),l=>l.media.srcObject),call.display];
      const tracks=inputs.flatMap(s=>s?.getAudioTracks()||[]);
      for(const [track,node] of sources)if(!tracks.includes(track)){node.disconnect();sources.delete(track);taps.delete(track);}
      for(const track of tracks)if(!sources.has(track)){
        const source=context.createMediaStreamSource(new MediaStream([track]));
        source.connect(mixed);sources.set(track,source);
        if(state.speakers){
          const meter=context.createAnalyser();
          meter.fftSize=sample.length;source.connect(meter);taps.set(track,meter);
        }
      }
      if(state.speakers && origin!==undefined){
        const now=Math.floor(performance.now()-origin);
        const ids=[call.peer,...call.links.keys()];
        inputs.forEach((stream,i)=>{
          const slot=state.slots.indexOf(ids[i]);
          if(slot>=0)for(const track of stream?.getAudioTracks()||[])observe(track,slot,now);
        });
      }
      if(mode==='audio')return;
      paint.fillStyle='#141922';paint.fillRect(0,0,1280,720);
      const videos=[call.preview,...Array.from(call.links.values(),l=>l.media)].filter(v=>v?.videoWidth);
      const w=videos.length>1?640:1280,h=videos.length>2?360:720;
      videos.forEach((v,i)=>{
        const scale=Math.min(w/v.videoWidth,h/v.videoHeight),width=v.videoWidth*scale,height=v.videoHeight*scale;
        paint.drawImage(v,(i%2)*w+(w-width)/2,Math.floor(i/2)*h+(h-height)/2,width,height);
      });
    };
    call.capture=()=>{
      clearInterval(timer);
      if(recorder&&recorder.state!=='inactive')recorder.stop();
      output.getTracks().forEach(track=>track.stop());
      for(const node of sources.values())node.disconnect();
      context.close().catch(()=>{});
      call.audioContext=null;
    };
    draw();
    if(mode==='video')output.addTrack(canvas.captureStream(20).getVideoTracks()[0]);
    recorder=new MediaRecorder(output);
    recorder.ondataavailable=event=>{
      if(event.data.size){chunks.push(event.data);size+=event.data.size;}
      if(size>=256*1024*1024&&call.capture){
        this.status.textContent='Local recording reached 256 MiB. Saving now.';
        this.leave();
      }
    };
    recorder.onerror=()=>{if(this.call===call)this.leave();this.status.textContent='Recording failed. Check any saved partial file.';};
    recorder.onstop=()=>{
      if(!size){this.status.textContent='No recording data received.';return;}
      const type=chunks[0].type||recorder.mimeType;
      const name='meet-'+Date.now()+(type.includes('mp4')?'.mp4':'.webm');
      const blob=new Blob(chunks,{type});
      const link=RoomUI.node('a','Save '+name);
      link.href=URL.createObjectURL(blob);link.download=name;
      this.root.append(link);link.click();
      if(state.speakers){
        const saveTimeline=async()=>{
          if(overflow)throw Error('Speaker activity limit reached. No timeline saved.');
          const hash=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer());
          const digest=Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,'0')).join('');
          const metadata=JSON.stringify({version:1,consent:state.id,digest,spans});
          const side=RoomUI.node('a','Save speaker timeline');
          side.href=URL.createObjectURL(new Blob([metadata],{type:'application/json'}));
          side.download=name+'.json';this.root.append(side);
          setTimeout(()=>{URL.revokeObjectURL(side.href);side.remove();},300000);
        };
        saveTimeline().catch(error=>{this.status.textContent='Timeline unavailable. '+error.message;});
      }
      setTimeout(()=>{URL.revokeObjectURL(link.href);link.remove();},300000);
    };
    timer=setInterval(draw,50);
    origin=performance.now();recorder.start(1000);
    recorder.onstart=()=>{if(this.call!==call)this.endCapture(call);};
  }
  recordingState(call,state,mayRecord){
    if(!call.recordPanel){
      call.recordPanel=RoomUI.node('section');
      call.recordPanel.setAttribute('role','status');
      this.controls.append(call.recordPanel);
    }
    const panel=call.recordPanel;
    if(!state?.active||!state.mine||state.id!==call.recordID)this.endCapture(call);
    if(state?.active&&state.mine&&state.id!==call.stoppedID){
      if(!call.capture)this.captureMeeting(call,state.mode,state);
      clearTimeout(call.lease);
      call.lease=setTimeout(()=>{if(this.call===call){this.leave();this.callStatus.textContent='Recording stopped. Consent check timed out.';}},4000);
    }
    const signature=JSON.stringify([state,mayRecord]);
    if(signature===call.recordSignature)return;
    call.recordSignature=signature;call.recordID=state?.id;
    panel.replaceChildren();
    const reply=async(decision,mode)=>{
      if(this.call!==call)return;
      if(decision==='stop'){call.stoppedID=state.id;this.endCapture(call);}
      if(decision==='request'){
        if(call.audioContext)await call.audioContext.close();
        call.audioContext=new AudioContext();await call.audioContext.resume();
      }
      try{
        await this.request('recording',{peer:call.peer,decision,mode,speakers:state?.speakers??!!call.labelTracks,id:state?.id});
        if(decision==='stop')panel.textContent='Recording stopped';
      }catch(error){if(this.call===call)this.leave();throw error;}
    };
    if(!state){
      if(mayRecord&&window.MediaRecorder&&window.AudioContext){
        const label=RoomUI.node('label','Include microphone activity and display names for speaker labels (room stores names for 30 days) ');
        const opt=RoomUI.node('input');opt.type='checkbox';opt.checked=false;call.labelTracks=false;
        opt.onchange=()=>{call.labelTracks=opt.checked;};label.append(opt);panel.append(label);
        panel.append(this.button('Request audio recording',()=>reply('request','audio')));
        if(HTMLCanvasElement.prototype.captureStream)panel.append(this.button('Request video recording',()=>reply('request','video')));
      }
      return;
    }
    const detail=state.mode==='video'?'audio and video including shared screens':'audio';
    panel.append(RoomUI.node('strong',(state.active?'● Recording · ':'Consent requested · ')+state.by+' saves '+detail+' locally · '+state.count+'/'+state.total+' approved '));
    if(state.speakers)panel.append(RoomUI.node('p','Includes microphone activity and display names. The room stores names for 30 days. Labels attached to saved recordings remain until removed.'));
    if(!state.approved)panel.append(this.button(state.speakers?'Allow recording and speaker labels':'Allow recording',()=>reply('approve')));
    panel.append(this.button(state.approved?'Stop recording':'Decline recording',()=>reply('stop')));
  }
  leave(){
    this.stopCameraPreview();
    const call=this.call;this.call=null;
    if(!call)return;
    clearTimeout(call.timer);
    this.endCapture(call);
    call.audioContext?.close().catch(()=>{});
    call.cancelKey?.();call.sfu?.disconnect();call.mediaWorker?.terminate();
    call.releaseDisplay?.();call.effect?.dispose();
    call.stream?.getTracks().forEach(track=>track.stop());
    call.links.forEach(link=>{link.control?.close();link.pc.close();});
    this.request('call_leave',{peer:call.peer}).catch(()=>{});
    this.video.replaceChildren();this.callStatus.textContent="";this.idle();
  }
  async devices(call,preview){
    const {stream,links}=call;
    const devices=await navigator.mediaDevices.enumerateDevices();
    if(this.call!==call)return;
    for(const [kind,label] of [['audioinput','Microphone'],['videoinput','Camera'],['audiooutput','Speaker']]){
      const choices=devices.filter(d=>d.kind===kind&&d.deviceId);
      const type=kind==='videoinput'?'video':'audio';
      const track=()=>stream.getTracks().find(t=>t.kind===type);
      const output=kind==='audiooutput';
      if(call.effect&&type==='video')continue;
      if(!choices.length||(output?!preview.setSinkId:!track()))continue;
      const select=RoomUI.node('select');
      select.setAttribute('aria-label',label);
      choices.forEach((d,i)=>select.add(new Option(d.label||label+' '+(i+1),d.deviceId)));
      select.value=output?'default':track().getSettings().deviceId;
      select.onchange=async()=>{
        select.disabled=true;
        let next;
        try{
          if(output){
            for(const {media} of links.values())await media.setSinkId(select.value);
            call.sink=select.value;
          }else{
            const replacement=await navigator.mediaDevices.getUserMedia({[type]:{...(type==='audio'?call.audioSettings:{width:{ideal:1280},height:{ideal:720}}),deviceId:{exact:select.value}}});
            next=replacement.getTracks()[0];
            if(this.call!==call){next.stop();return;}
            const old=track();next.enabled=old.enabled;
            if(type==='audio'&&call.shareMix)call.shareMix.connect(next);
            else if(type!=='video'||!call.screen)await this.replaceTrack(call,next);
            stream.removeTrack(old);stream.addTrack(next);old.stop();
          }
        }catch(error){
          next?.stop();this.callStatus.textContent=error.message;
          select.value=output?(call.sink||'default'):track().getSettings().deviceId;
        }finally{select.disabled=false;}
      };
      const field=RoomUI.node('label',label);field.append(select);this.controls.append(field);
    }
    if(!navigator.mediaDevices.getDisplayMedia||!stream.getVideoTracks().length)return;
    const options=RoomUI.node('details'),sound=RoomUI.node('input'),draw=RoomUI.node('input'),surface=RoomUI.node('select');
    options.append(RoomUI.node('summary','Presentation settings'));
    for(const [name,value] of [['Choose in browser',''],['Entire screen','monitor'],['Application window','window'],['Browser tab','browser']])surface.add(new Option(name,value));
    surface.setAttribute('aria-label','Preferred presentation source');options.append(surface);
    for(const [input,label,available] of [[sound,'Include tab or system audio (independent of microphone mute)',window.AudioContext],
        [draw,'Annotate presentation',HTMLCanvasElement.prototype.captureStream]]){
      input.type='checkbox';
      if(available){const node=RoomUI.node('label',label);node.prepend(input);options.append(node);}
    }
    options.append(RoomUI.node('p','Source preference is a hint. Check the browser picker before sharing. System audio can include notifications or meeting sound.'));
    const release=()=>{
      call.display?.getTracks().forEach(t=>t.stop());call.display=null;
      call.shareMix?.output.getTracks().forEach(t=>t.stop());
      call.shareMix?.context.close().catch(()=>{});call.shareMix=null;
      call.presentation?.dispose();call.presentation=null;
      for(const link of call.links.values())link.control?.refresh();
      call.screen?.stop();call.screen=null;
      for(const field of [surface,sound,draw])field.disabled=false;
      sound.checked=false;
    };
    call.releaseDisplay=release;
    const stop=async()=>{
      if(!call.display)return;
      release();
      if(this.call!==call)return;
      share.textContent='Share screen';preview.srcObject=call.effect?new MediaStream([call.effect.track]):stream;this.callStatus.textContent='Sharing stopped.';
      try{
        await this.replaceTrack(call,call.effect?.track||stream.getVideoTracks()[0]);
        await this.replaceTrack(call,stream.getAudioTracks()[0]);
      }catch(error){this.leave();this.callStatus.textContent=error.message;}
    };
    const share=this.button('Share screen',async()=>{
      if(call.display)return stop();
      if(!call.allowShare)return;
      const include=sound.checked,annotate=draw.checked;
      const display=await navigator.mediaDevices.getDisplayMedia({
        video:surface.value?{displaySurface:surface.value}:true,audio:include,systemAudio:include?'include':'exclude'
      });
      if(this.call!==call||!call.allowShare){display.getTracks().forEach(t=>t.stop());return;}
      for(const field of [surface,sound,draw])field.disabled=true;
      call.display=display;
      const raw=display.getVideoTracks()[0];raw.onended=stop;
      try{
        if(include&&display.getAudioTracks().length){
          const context=new AudioContext(),dest=context.createMediaStreamDestination();
          const mix=call.shareMix={context,output:dest.stream};
          mix.connect=track=>{
            mix.mic?.disconnect();mix.mic=context.createMediaStreamSource(new MediaStream([track]));mix.mic.connect(dest);
          };
          mix.connect(stream.getAudioTracks()[0]);
          context.createMediaStreamSource(new MediaStream(display.getAudioTracks())).connect(dest);
          await context.resume();
          if(call.display!==display)return;
          await this.replaceTrack(call,mix.output.getAudioTracks()[0]);
          if(call.display!==display)return;
          this.callStatus.textContent='Presentation audio is live, including when you mute your microphone.';
        }else if(include)this.callStatus.textContent='No system audio supplied. Sharing video only.';
        if(annotate){
          call.presentation=this.annotationSurface(display);
          await call.presentation.start();
          for(const link of call.links.values())link.control?.refresh();
          if(call.display!==display)return;
        }
        call.screen=call.presentation?.track||raw;
        await this.replaceTrack(call,call.screen);
        if(call.display===display){
          preview.srcObject=new MediaStream([call.screen]);
          share.textContent='Stop sharing';
        }
      }catch(error){await stop();throw error;}
    });
    options.hidden=share.hidden=!call.allowShare;
    call.shareOptions=options;call.shareButton=share;call.stopShare=stop;
    this.controls.append(options,share);
  }
  annotationSurface(display){
    const board=RoomUI.node('section'),video=RoomUI.node('video'),canvas=RoomUI.node('canvas'),ink=RoomUI.node('canvas');
    video.srcObject=display;video.muted=true;video.playsInline=true;
    const paint=canvas.getContext('2d'),layer=ink.getContext('2d'),color=RoomUI.node('input');
    let timer,track,drawing=false,disposed=false;
    color.type='color';color.value='#ff3949';color.setAttribute('aria-label','Annotation color');
    canvas.style.cssText='width:100%;max-width:960px;touch-action:none;cursor:crosshair';
    canvas.setAttribute('aria-label','Draw on shared screen using a mouse or stylus');
    const point=e=>{
      const box=canvas.getBoundingClientRect();
      return [(e.clientX-box.left)*canvas.width/box.width,(e.clientY-box.top)*canvas.height/box.height];
    };
    canvas.onpointerdown=e=>{
      canvas.setPointerCapture(e.pointerId);drawing=true;layer.beginPath();layer.moveTo(...point(e));
      layer.lineWidth=5;layer.strokeStyle=color.value;layer.lineCap='round';layer.lineJoin='round';
    };
    canvas.onpointermove=e=>{if(drawing){layer.lineTo(...point(e));layer.stroke();}};
    canvas.onlostpointercapture=canvas.onpointerup=canvas.onpointercancel=()=>{drawing=false;};
    const focus=RoomUI.node('output'),stop=this.button('Revoke presentation control',()=>revoke());
    let controller=null,lease='',until=0,expiry,x=.5,y=.5,zoom=1;
    const reset=()=>{x=y=.5;zoom=1;};
    const revoke=expected=>{
      if(!controller||(expected&&controller!==expected))return;
      controller.send('end',lease);controller=null;lease='';reset();
      clearTimeout(expiry);stop.hidden=true;focus.textContent='';
    };
    const grant=peer=>{
      revoke();
      lease=crypto.randomUUID();
      if(!peer.send('grant',lease)){lease='';throw Error('Participant unavailable.');}
      until=performance.now()+120000;controller=peer;
      focus.textContent=peer.name+' controls zoom and pointer for up to two minutes.';
      stop.hidden=false;expiry=setTimeout(()=>revoke(peer),120000);
    };
    const command=(peer,key,op)=>{
      if(disposed||controller!==peer||key!==lease)return;
      if(performance.now()>=until||op==='release'){revoke();return;}
      switch(op){
        case 'reset':reset();break;
        case 'in':zoom=Math.min(3,zoom+.25);break;
        case 'out':zoom=Math.max(1,zoom-.25);break;
        case 'left':x=Math.max(0,x-.05/zoom);break;
        case 'right':x=Math.min(1,x+.05/zoom);break;
        case 'up':y=Math.max(0,y-.05/zoom);break;
        case 'down':y=Math.min(1,y+.05/zoom);break;
      }
    };
    const render=()=>{
      if(controller&&performance.now()>=until)revoke();
      const w=canvas.width,h=canvas.height;
      const dx=Math.max(0,Math.min(zoom-1,x*zoom-.5))*w;
      const dy=Math.max(0,Math.min(zoom-1,y*zoom-.5))*h;
      paint.drawImage(video,-dx,-dy,w*zoom,h*zoom);
      paint.drawImage(ink,0,0);
      if(controller){
        paint.beginPath();paint.arc(x*w*zoom-dx,y*h*zoom-dy,10,0,Math.PI*2);
        paint.fillStyle='#e52348';paint.fill();paint.strokeStyle='#fff';paint.lineWidth=3;paint.stroke();
      }
    };
    stop.hidden=true;focus.setAttribute('role','status');board.append(focus,stop);
    board.append(canvas,color,this.button('Clear annotations',()=>layer.clearRect(0,0,ink.width,ink.height)));
    return {
      grant,revoke,command,
      get track(){return track;},
      start:async()=>{
        await video.play();if(disposed)return;
        const ratio=Math.min(1,1920/video.videoWidth,1080/video.videoHeight);
        canvas.width=ink.width=Math.max(2,Math.floor(video.videoWidth*ratio/2)*2);
        canvas.height=ink.height=Math.max(2,Math.floor(video.videoHeight*ratio/2)*2);

        render();timer=setInterval(render,50);
        track=canvas.captureStream(20).getVideoTracks()[0];this.controls.after(board);
      },
      dispose:()=>{revoke();disposed=true;clearInterval(timer);track?.stop();video.pause();video.srcObject=null;board.remove();}
    };
  }
  async replaceTrack(call,next){
    const changed=[];
    try{
      for(const {pc} of call.links.values()){
        const sender=pc.getSenders().find(s=>s.track?.kind===next.kind);
        if(sender){
          changed.push([sender,sender.track]);
          await sender.replaceTrack(next);
        }
      }
    }catch(error){
      await Promise.allSettled(changed.map(([sender,old])=>sender.replaceTrack(old)));
      throw error;
    }
  }
  async watchLobby(){
    const lobby=this.lobby;
    if(this.closed||!lobby)return;
    try{
      const rows=await this.request('lobby');
      if(this.closed||lobby!==this.lobby)return;
      if(this.lobbyKey!==JSON.stringify(rows)){
        this.lobbyKey=JSON.stringify(rows);this.lobby.replaceChildren();
        for(const {peer,name,member} of rows){
          const row=RoomUI.node('p',name+' · '+member.slice(0,8)+' is waiting ');
          for(const allow of [true,false])row.append(this.button(allow?'Admit':'Decline',async()=>{
            await this.request('admission',{peer,allow});row.remove();
          }));
          this.lobby.append(row);
        }
      }
    }catch(error){this.callStatus.textContent=error.message;}
    if(!this.closed&&lobby===this.lobby)this.lobbyTimer=setTimeout(()=>this.watchLobby(),2500);
  }
  async connectSFU(call,video){
    if(!window.LivekitClient){
      await new Promise((resolve,reject)=>{
        const script=document.createElement('script');
        script.src='/livekit.js';script.onload=resolve;
        script.onerror=()=>reject(Error('Could not load the local LiveKit client.'));
        document.head.append(script);
      });
    }
    if(this.call!==call)return;
    const {Room,RoomEvent,Track}=window.LivekitClient;
    let encryption;
    if(call.encryptedMedia){
      const sdk=window.LivekitClient;
      if(!sdk.isE2EESupported?.()||!window.Worker)throw Error('This browser cannot join encrypted calls.');
      const bytes=await new Promise((resolve,reject)=>{
        const input=RoomUI.node('input'),panel=RoomUI.node('section');
        input.type='password';input.autocomplete='off';input.maxLength=64;input.spellcheck=false;
        input.setAttribute('aria-label','64-character meeting media key');
        const cancel=()=>{input.value='';panel.remove();reject(Error('Media key entry cancelled.'));};
        call.cancelKey=cancel;
        panel.append(RoomUI.node('p','Enter the 64 hex characters supplied by the host through a separate secure channel.'),input,
          this.button('Use media key',()=>{
            if(!/^[a-fA-F0-9]{64}$/.test(input.value))throw Error('Enter all 64 hexadecimal characters.');
            const value=Uint8Array.from(input.value.match(/../g),pair=>parseInt(pair,16));
            input.value='';panel.remove();call.cancelKey=null;resolve(value);
          }));
        this.controls.append(panel);input.focus();
      });
      const provider=new sdk.ExternalE2EEKeyProvider();
      try{await provider.setKey(bytes.buffer);}finally{bytes.fill(0);}
      if(this.call!==call)return;
      call.mediaWorker=new Worker('/media-worker.js');
      encryption={keyProvider:provider,worker:call.mediaWorker};
    }
    const ticket=await this.request('sfu_ticket',{peer:call.peer,encryptedMedia:call.encryptedMedia});
    if(!!ticket.encryptedMedia!==!!encryption)throw Error('Encryption settings changed. Rejoin the meeting.');

    if(this.call!==call)return;
    const room=call.sfu=new Room({
      ...(encryption?{encryption}:{}),
      adaptiveStream:true,dynacast:true,publishDefaults:{simulcast:true},
      audioCaptureDefaults:{echoCancellation:true,autoGainControl:true,noiseSuppression:true},
      videoCaptureDefaults:{resolution:{width:1280,height:720}}
    });
    const tracks=new Map();
    const attach=(track,participant,local=false)=>{
      if(this.call!==call||tracks.has(track)||(local&&track.kind===Track.Kind.Audio))return;
      const tile=RoomUI.node('figure'),media=track.attach();
      if(local)media.muted=true;
      if(track.kind===Track.Kind.Video){
        media.width=300;media.playsInline=true;
        const pin=this.button('Pin',()=>{
          media.width=media.width===300?600:300;
          pin.textContent=media.width===300?'Pin':'Unpin';
          if(media.width===600)this.video.prepend(tile);
        });
        tile.append(pin);
        if(document.pictureInPictureEnabled&&media.requestPictureInPicture){
          tile.append(this.button('Picture in picture',()=>media.requestPictureInPicture()));
        }
      }
      tile.append(media,RoomUI.node('figcaption',local?'You':participant.name||participant.identity));
      this.video.append(tile);tracks.set(track,tile);
    };
    const detach=track=>{
      if(!track)return;
      track.detach();tracks.get(track)?.remove();tracks.delete(track);
    };
    const rejectEncryption=()=>{
      if(this.call!==call)return;
      this.leave();this.callStatus.textContent='Media encryption failed. Check your key and browser support before rejoining.';
    };
    if(encryption)room.on(RoomEvent.EncryptionError,rejectEncryption);
    room.on(RoomEvent.TrackSubscribed,(track,publication,participant)=>{
      if(encryption&&!publication.isEncrypted)return rejectEncryption();
      attach(track,participant);
    })
      .on(RoomEvent.TrackUnsubscribed,detach)
      .on(RoomEvent.LocalTrackPublished,publication=>{if(publication.track)attach(publication.track,room.localParticipant,true);})
      .on(RoomEvent.LocalTrackUnpublished,publication=>{if(publication.track)detach(publication.track);})
      .on(RoomEvent.Reconnecting,()=>{this.callStatus.textContent='Reconnecting to meeting…';})
      .on(RoomEvent.Reconnected,()=>{this.callStatus.textContent='Meeting reconnected';})
      .on(RoomEvent.Disconnected,()=>{
        for(const track of tracks.keys())detach(track);
        if(this.call===call){this.leave();this.callStatus.textContent='Meeting connection closed.';}
      });
    const subscribeAudio=publication=>{
      if(publication.kind===Track.Kind.Audio)publication.setSubscribed(true);
    };
    const resubscribe=()=>{
      for(const participant of room.remoteParticipants.values())
        for(const publication of participant.trackPublications.values())subscribeAudio(publication);
    };
    if(call.audioOnly)room.on(RoomEvent.TrackPublished,subscribeAudio).on(RoomEvent.Reconnected,resubscribe);
    if(encryption)await room.setE2EEEnabled(true);
    if(this.call!==call)return;
    await room.connect(ticket.url,ticket.token,{autoSubscribe:!call.audioOnly});
    if(call.audioOnly&&this.call===call)resubscribe();
    if(this.call!==call){await room.disconnect();return;}
    this.callStatus.textContent=ticket.publish?'Connected · presenter':'Connected · audience';
    if(encryption)this.controls.append(RoomUI.node('strong','End-to-end encrypted media · chat excluded'));
    const local=room.localParticipant;
    const roster=RoomUI.node('details'),speaking=RoomUI.node('span');
    speaking.setAttribute('role','status');
    const renderRoster=()=>{
      const people=[...room.remoteParticipants.values()];
      roster.replaceChildren(RoomUI.node('summary','Participants · '+(people.length+1)));
      for(const participant of people){
        const row=RoomUI.node('div',participant.name||participant.identity);
        if(!participant.identity.startsWith('owner-')&&!participant.identity.startsWith(this.client.actor+'-'))row.append(this.reportButton({kind:'sfu',peer:ticket.identity,target:participant.identity}));
        if(this.client.role==='owner'||this.client.cohost){
          const remove=this.button('Remove',async()=>{
            if(!confirm('Queue removal for this device? Lock the meeting to prevent a new admission.'))return;
            await this.request('sfu_remove',{identity:participant.identity});
            remove.replaceWith(RoomUI.node('span','Removal queued'));
          });
          row.append(remove);
        }
        roster.append(row);
      }
    };
    room.on(RoomEvent.ParticipantConnected,renderRoster).on(RoomEvent.ParticipantDisconnected,renderRoster)
      .on(RoomEvent.Reconnected,renderRoster)
      .on(RoomEvent.ActiveSpeakersChanged,people=>{
        speaking.textContent=people.length?'Speaking · '+people.map(p=>p===local?'You':p.name||p.identity).join(', '):'';
      });
    renderRoster();
    this.controls.append(roster,speaking);
    if(ticket.publish){
      await local.setMicrophoneEnabled(true);
      if(this.call!==call){await room.disconnect();return;}
      if(video)await local.setCameraEnabled(true);
      if(this.call!==call){await room.disconnect();return;}
      for(const [label,prop,method] of [['microphone','isMicrophoneEnabled','setMicrophoneEnabled'],
          ['camera','isCameraEnabled','setCameraEnabled'],['screen share','isScreenShareEnabled','setScreenShareEnabled']]){
        if(call.audioOnly&&label!=='microphone')continue;
        if(label==='screen share'&&(!ticket.share||!navigator.mediaDevices?.getDisplayMedia))continue;
        const update=()=>{button.textContent=(local[prop]?'Stop ':'Start ')+label;};
        const button=this.button(label,async()=>{await local[method](!local[prop]);update();});
        room.on(RoomEvent.LocalTrackPublished,update).on(RoomEvent.LocalTrackUnpublished,update);
        update();this.controls.append(button);
      }
    }
    this.controls.append(this.button('Enable playback',()=>room.startAudio()));
    const devicePanel=RoomUI.node('span');
    const listDevices=async()=>{
      const devices=await navigator.mediaDevices.enumerateDevices();
      if(this.call!==call)return;
      devicePanel.replaceChildren();
      for(const [kind,label] of [['audioinput','Microphone'],['videoinput','Camera'],['audiooutput','Speaker']]){
        if(kind==='audiooutput'?!HTMLMediaElement.prototype.setSinkId:!ticket.publish)continue;
        const choices=devices.filter(d=>d.kind===kind&&d.deviceId);
        if(!choices.length)continue;
        const select=RoomUI.node('select');
        select.setAttribute('aria-label',label);
        const active=room.getActiveDevice(kind);
        choices.forEach((d,i)=>select.add(new Option(d.label||label+' '+(i+1),d.deviceId,false,d.deviceId===active)));
        select.onchange=async()=>{
          select.disabled=true;
          try{
            if(!await room.switchActiveDevice(kind,select.value))throw Error('Device switch failed');
          }catch(error){
            select.value=room.getActiveDevice(kind)||'';
            this.callStatus.textContent=error.message;
          }finally{select.disabled=false;}
        };
        const container=RoomUI.node('label',label+' ');
        container.append(select);devicePanel.append(container);
      }
    };
    this.controls.append(this.button('Refresh devices',listDevices),devicePanel);
    listDevices().catch(error=>{if(this.call===call)this.callStatus.textContent=error.message;});
    const broadcast=RoomUI.node('output');
    this.controls.append(broadcast);
    let updateOutputs;
    if(ticket.outputs?.length){
      const panel=RoomUI.node('details'),history=RoomUI.node('section'),notice=RoomUI.node('output');
      let busy=false;
      panel.append(RoomUI.node('summary','Presenter recording and livestream'),
        RoomUI.node('p','Only your camera and microphone are sent to the configured service. Remote tracks and screen sharing are excluded. Use headphones to avoid recording other people through your microphone.'));
      updateOutputs=async(op='status',mode)=>{
        if(busy||this.call!==call)return;
        if(op==='start'&&!confirm('I consent to '+(mode==='stream'?'broadcasting live to the configured RTMPS destination':'recording to the configured cloud bucket')+' from my camera and microphone. Anyone else in range has agreed. Continue?'))return;
        busy=true;notice.textContent='Checking LiveKit Egress…';
        try{
          const reply=await this.request('presenter_output',{identity:ticket.identity,op,mode,consent:op==='start'});
          history.replaceChildren();
          for(const job of reply.jobs)history.append(RoomUI.node('p',
            new Date(job.started*1000).toLocaleString()+' · '+job.mode+' · '+job.state+' '+job.object_key));
          notice.textContent=reply.jobs.length?'Status updated.':'No outputs for this connection.';
          if(reply.jobs.some(job=>['EGRESS_STARTING','EGRESS_ACTIVE','EGRESS_ENDING'].includes(job.state)))
            broadcast.textContent='Presenter output running or pending.';
          else broadcast.textContent='';
        }catch(error){notice.textContent=error.message;broadcast.textContent='Presenter output status unknown. Check Egress.';}
        finally{busy=false;}
      };
      for(const mode of ticket.outputs)panel.append(this.button(mode==='record'?'Record my feed to cloud':'Livestream my feed',()=>updateOutputs('start',mode)));
      panel.append(this.button('Stop my outputs',()=>updateOutputs('stop')),this.button('Refresh output status',()=>updateOutputs()),notice,history);
      this.controls.append(panel);
    }
    let interruptions=0;
    const check=async()=>{
      if(this.call!==call)return;
      try{
        const current=await this.request('sfu_status',{identity:ticket.identity});
        if(this.call!==call)return;
        if(!current.admitted)throw Error('Meeting access ended.');
        if(current.presenterModes?.length){
          broadcast.textContent='Presenter camera and microphone output · '+current.presenterModes.join(' + ');
          if(updateOutputs)updateOutputs();
        }else if(!updateOutputs)broadcast.textContent='';
        if(interruptions)this.callStatus.textContent='Meeting access confirmed';
        interruptions=0;
        call.timer=setTimeout(check,6000);
      }catch(error){
        if(this.call!==call)return;
        const transient=['TypeError','TimeoutError','NetworkError'].includes(error.name);
        if(transient&&++interruptions<=3){
          this.callStatus.textContent='Connection interrupted. Retrying meeting access…';
          call.timer=setTimeout(check,1000*2**interruptions);
        }else{
          this.leave();this.callStatus.textContent=error.message;
        }
      }
    };
    call.timer=setTimeout(check,6000);
  }
  async huddle(video){
    if(!this.call){
      if(!confirm('Join the room call with microphone'+(video?' and camera':'')+'? Direct connections reveal your network address to other participants.'))return;
      const joining=this.join(video);
      this.controls.scrollIntoView({block:'center'});
      await joining;
    }else this.controls.scrollIntoView({block:'center'});
  }
  async join(video,audioOnly=false){
    const choice=video&&!this.call?this.cameraChoice?.():null;
    this.leave();
    const call=this.call={peer:crypto.randomUUID(),links:new Map(),audioOnly};
    this.controls.replaceChildren(this.button('Leave call',()=>this.leave()));
    this.callStatus.textContent='';
    try{
      while(this.call===call){
        const result=await this.request('knock',{peer:call.peer});
        if(this.call!==call)return;
        if(result.state==='denied')throw Error('The host declined this request.');
        if(result.state==='allowed'){
          if(result.sfu){
            if(choice?.mode)throw Error('This room uses an SFU. Choose Original camera to join without effects.');
            call.encryptedMedia=!!result.encryptedMedia;
            await this.connectSFU(call,video);return;
          }
          break;
        }
        this.callStatus.textContent='Waiting for the host to admit this device…';
        await new Promise(resolve=>setTimeout(resolve,2000));
      }
      if(this.call!==call)return;
      this.callStatus.textContent='';
      const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true},video:video?{width:{ideal:1280},height:{ideal:720}}:false});
      if(this.call!==call){stream.getTracks().forEach(t=>t.stop());return;}
      call.stream=stream;
      if(choice?.mode){
        const effect=await this.cameraEffect(stream,choice.mode,choice.file);
        if(this.call!==call){effect.dispose();return;}
        call.effect=effect;
      }
      call.audioSettings={echoCancellation:true,noiseSuppression:true,autoGainControl:true};
      this.directControls(call);
      const preview=RoomUI.node('video');preview.muted=true;preview.autoplay=true;preview.playsInline=true;preview.width=210;preview.srcObject=call.effect?new MediaStream([call.effect.track]):stream;
      call.preview=preview;
      if(video)this.video.append(preview);
      for(const track of stream.getTracks()){
        const kind=track.kind==='video'?'camera':'microphone';
        const toggle=this.button('Disable '+kind,()=>{
          const current=stream.getTracks().find(t=>t.kind===track.kind);
          current.enabled=!current.enabled;
          if(current.kind==='video'&&call.effect)call.effect.track.enabled=current.enabled;
          toggle.textContent=(current.enabled?'Disable ':'Enable ')+kind;
        });
        if(track.kind==='audio')call.micToggle=toggle;
        this.controls.append(toggle);
      }
      this.devices(call,preview).catch(error=>this.callStatus.textContent=error.message);
      await this.poll(call,'call_join');
    }catch(error){if(this.call===call)this.leave();throw error;}
  }
  async callRequest(call,action,fields){
    for(let attempt=0;;attempt++){
      if(call!==this.call)throw Error('Call ended');
      try{return await this.request(action,fields);}
      catch(error){
        if(attempt>=2||!(error instanceof TypeError||error.name==='TimeoutError'||error.name==='AbortError'))throw error;
        await new Promise(resolve=>setTimeout(resolve,350*2**attempt));
      }
    }
  }
  async network(link){
    const report=await link.pc.getStats();
    link.volume=0;
    const info=[];
    let budget=Infinity,loss=null;
    for(const stat of report.values()){
      if(stat.type==='transport'&&stat.dtlsState==='connected')
        info.push(['DTLS connected',stat.dtlsCipher,stat.srtpCipher].filter(Boolean).join(' · '));
      if(stat.type==='candidate-pair'&&stat.nominated&&stat.state==='succeeded'&&stat.availableOutgoingBitrate>0)
        budget=Math.min(budget,stat.availableOutgoingBitrate);
      if(stat.type==='remote-inbound-rtp'&&stat.kind==='video'&&Number.isFinite(stat.fractionLost))
        loss=Math.max(loss||0,stat.fractionLost);
      if(stat.type==='inbound-rtp'&&stat.kind==='audio'&&Number.isFinite(stat.audioLevel))link.volume=stat.audioLevel;
      if(stat.type==='candidate-pair'&&stat.nominated&&stat.state==='succeeded'&&Number.isFinite(stat.currentRoundTripTime))
        info.push(Math.round(stat.currentRoundTripTime*1000)+' ms RTT');
      if(stat.type==='inbound-rtp'&&stat.kind==='video'){
        const packets=stat.packetsReceived+stat.packetsLost;
        if(packets>0)info.push((Math.max(0,stat.packetsLost)*100/packets).toFixed(1)+'% video loss');
        if(stat.frameWidth)info.push(stat.frameWidth+'×'+stat.frameHeight);
      }
    }
    const sender=link.pc.getSenders().find(s=>s.track?.kind==='video');
    if(sender?.setParameters&&!link.adjusting&&(Number.isFinite(budget)||loss!==null)){
      const params=sender.getParameters();
      if(params.encodings?.length===1){
        const previous=link.ceiling||1800000;
        const target=Math.round(Math.max(96000,Math.min(2500000,budget*.8,
          loss>.08?previous*.7:loss>.02?previous:previous*1.12)));
        if(Math.abs(previous-target)>previous*.08){
          link.adjusting=true;
          try{
            params.encodings[0].maxBitrate=target;
            await sender.setParameters(params);
            link.ceiling=target;
          }catch{info.push('Browser bandwidth control');}
          finally{link.adjusting=false;}
        }
      }
    }
    if(link.ceiling)info.push(Math.round(link.ceiling/1000)+' kbps cap');
    link.metrics.textContent=info.join(' · ');
  }
  async poll(call,action){
    try{
      const {peer,links,stream}=call;
      const state=await this.callRequest(call,action,{peer,ack:call.ack||0});
      if(state.ice)call.ice=state.ice;
      if(this.call!==call)return;
      this.recordingState(call,state.recording,state.mayRecord);
      call.spotlight=state.spotlight;
      if(state.mute_id&&state.mute_id!==call.muteID){
        call.muteID=state.mute_id;
        if(call.shareMix)await call.stopShare();
        for(const track of stream.getAudioTracks())track.enabled=false;
        if(call.micToggle)call.micToggle.textContent='Enable microphone';
        this.callStatus.textContent='A host muted your microphone. Only you can turn it back on.';
      }
      const feedback=state.peers.filter(p=>p.raised||p.emoji).map(p=>p.name+' '+(p.raised?'✋ ':'')+(p.emoji||'')).join(' · ');
      if(call.feedback.textContent!==feedback)call.feedback.textContent=feedback;
      call.allowShare=state.share===true;
      if(call.shareButton)call.shareButton.hidden=!call.allowShare;
      if(call.shareOptions)call.shareOptions.hidden=!call.allowShare;
      if(!call.allowShare&&call.display)await call.stopShare();
      if(call!==this.call)return;
      for(const [id,link] of links)if(!state.peers.some(p=>p.id===id&&p.generation===link.generation)){
        link.control?.close();link.pc.close();link.tile.remove();links.delete(id);
      }
      for(const {id,name,reportable,owner,generation} of state.peers){
        if(links.has(id))continue;
        const pc=new RTCPeerConnection(call.ice),tile=RoomUI.node('figure'),media=RoomUI.node(call.audioOnly?'audio':'video');
        media.autoplay=true;media.playsInline=true;media.controls=true;media.width=260;
        tile.append(media,RoomUI.node('figcaption',name));this.video.append(tile);
        const send=(kind,value)=>this.callRequest(call,'signal',{peer,target:id,targetGeneration:generation,kind,value:JSON.stringify(value),nonce:crypto.randomUUID()});
        const metrics=RoomUI.node('small');
        tile.insertBefore(metrics,tile.lastChild);
        links.set(id,{pc,tile,media,metrics,send,generation,created:Date.now(),pending:[]});
        if(call.sink)media.setSinkId(call.sink).catch(error=>this.callStatus.textContent=error.message);
        const link=links.get(id);
        link.pin=this.button('Pin',()=>{
          call.pinned=call.pinned===id?null:id;this.layoutCall(call);
        });
        tile.insertBefore(link.pin,tile.lastChild);
        if(['admin','owner'].includes(this.client.role)){
          const control=control=>this.request('call_feedback',{peer,target:id,control});
          link.spot=this.button('Spotlight',()=>control(call.spotlight===id?'clear':'spotlight'));
          tile.insertBefore(link.spot,tile.lastChild);
          if(!owner)tile.insertBefore(this.button('Mute participant',()=>control('mute')),tile.lastChild);
        }
        this.privateChat(call,link,name,peer<id);
        if(reportable)tile.insertBefore(this.reportButton({kind:'direct',peer,target:id}),tile.lastChild);
        if(this.client.role==='owner'||this.client.cohost)tile.insertBefore(this.button('Remove from call',async()=>{
          if(confirm('Disconnect this device? Lock the meeting to prevent rejoining.'))await this.request('remove_peer',{peer:id});
        }),tile.lastChild);
        if(document.pictureInPictureEnabled&&media.requestPictureInPicture)
          tile.insertBefore(this.button('Picture in picture',()=>media.requestPictureInPicture()),tile.lastChild);
        pc.ontrack=e=>{
          if(call.audioOnly&&e.track.kind==='video')return;
          media.srcObject=call.audioOnly?new MediaStream([e.track]):e.streams[0];
        };
        pc.onicecandidate=e=>{if(e.candidate)send('candidate',e.candidate).catch(err=>this.callStatus.textContent=err.message);};
        pc.onconnectionstatechange=()=>{tile.lastChild.textContent=name+' · '+pc.connectionState;};
        for(const t of stream.getTracks()){
          const outbound=t.kind==='video'?(call.screen||call.effect?.track||t):(call.shareMix?.output.getAudioTracks()[0]||t);
          pc.addTrack(outbound,stream);
        }
        if(peer<id){
          if(!call.audioOnly&&!stream.getVideoTracks().length)pc.addTransceiver('video',{direction:'recvonly'});
          await pc.setLocalDescription(await pc.createOffer());await send('offer',pc.localDescription);
        }
        if(call!==this.call)return;
      }
      this.layoutCall(call);
      for(const signal of state.signals){
        const link=links.get(signal.peer);
        if(!link||link.generation!==signal.generation)continue;
        const {pc,pending,send}=link;
        try{
        const value=JSON.parse(signal.value);
        if(signal.kind==='candidate'){
          if(pc.remoteDescription){
            try{await pc.addIceCandidate(value);}
            catch(error){
              if(error.name!=='OperationError')throw error;
              if(pending.length<64)pending.push(value);
            }
          }else if(pending.length<64)pending.push(value);
        }else{
          await pc.setRemoteDescription(value);
          for(const candidate of pending.splice(0)){
            if(candidate.usernameFragment&&!value.sdp.includes('a=ice-ufrag:'+candidate.usernameFragment))continue;
            await pc.addIceCandidate(candidate);
          }
          if(signal.kind==='offer'){
            if(call.audioOnly)for(const transceiver of pc.getTransceivers()){
              if(transceiver.receiver.track.kind==='video')transceiver.direction='inactive';
            }
            await pc.setLocalDescription(await pc.createAnswer());await send('answer',pc.localDescription);
          }
        }
        }catch(error){
          link.metrics.textContent='Peer negotiation interrupted: '+error.message;
          link.failedSince ||= Date.now();
        }
      }
      if(state.signals.length)call.ack=state.signals[state.signals.length-1].seq;
      for(const [id,link] of links){
        const pc=link.pc;
        if(pc.connectionState==='connected'){
          link.failedSince=0;link.restarts=0;link.nextRetry=0;
        }else if(['disconnected','failed'].includes(pc.connectionState)||Date.now()-link.created>15000){
          link.failedSince ||= Date.now();
          if(peer<id&&pc.signalingState==='have-local-offer'&&Date.now()-link.failedSince>=12000&&Date.now()>=(link.nextRetry||0))
            try{await pc.setLocalDescription({type:'rollback'});}
            catch(error){link.nextRetry=Date.now()+4000;link.metrics.textContent='Peer recovery pending: '+error.message;continue;}
          if(peer<id&&pc.signalingState==='stable'&&Date.now()-link.failedSince>=4000&&
             (!link.nextRetry||Date.now()>=link.nextRetry)){
            link.restarts=(link.restarts||0)+1;
            link.nextRetry=Date.now()+Math.min(30000,2000*2**link.restarts);
            link.metrics.textContent='Recovering connection…';
            try{
              await pc.setLocalDescription(await pc.createOffer({iceRestart:true}));
              await link.send('offer',pc.localDescription);
            }catch(error){link.metrics.textContent='Peer retry pending: '+error.message;}
          }
        }
      }
      if(!call.nextStats||Date.now()>=call.nextStats){
        call.nextStats=Date.now()+(call.follow?900:3000);
        for(const link of links.values())this.network(link).catch(()=>{link.metrics.textContent='Metrics unavailable';});
      }
      if(this.call===call)call.timer=setTimeout(()=>this.poll(call,'call_poll'),1000);
    }catch(error){if(this.call===call){this.leave();this.callStatus.textContent=error.message;}}
  }
  close(){
    for(const event of ['online','pageshow','storage'])window.removeEventListener(event,this.resume);
    document.removeEventListener('visibilitychange',this.resume);
    this.closed=true;clearTimeout(this.lobbyTimer);this.stopRecording?.();if(this.recordURL)URL.revokeObjectURL(this.recordURL);clearTimeout(this.timer);this.leave();}
}

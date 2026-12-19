async function openCollaboration(project,target,channel=false){
  if($('#collaboration-workspace')||(D.role&&D.role!=='owner'))return;
  const dialog=overlay('collaboration-workspace',`
    <header class="knowledge-head"><h2>Collaboration</h2><button class="btn sm" data-close>Close</button></header>
    <div class="project-toolbar"><label>Room <select data-rooms></select></label><button class="btn sm" data-new>New room</button><button class="btn sm" data-personal>Personal meeting room</button>
      <button class="btn sm" data-category>Change category</button>
      <button class="btn sm" data-flows>Room automations</button><button class="btn sm" data-directory>Workspace access</button>
      <button class="btn sm" data-read-chat>Summarize messages</button><button class="btn sm" data-minutes>Meeting notes</button>
      <button class="btn sm" data-publish disabled>Publish to linked note</button></div>
    <p aria-live="polite" data-status></p><div data-client hidden></div>`,'collab-dialog');
  const frame=dialog.querySelector('.dlg'),choose=dialog.querySelector('[data-rooms]'),status=dialog.querySelector('[data-status]'),
    region=dialog.querySelector('[data-client]'),publish=dialog.querySelector('[data-publish]');
  frame.setAttribute('role','dialog');frame.setAttribute('aria-modal','true');frame.setAttribute('aria-label','Collaboration');
  const send=data=>api('/api/collaboration',data),client=new SharedRoomClient(region,send);
  const transport=await send({action:'transport'});
  status.textContent=transport.error||(!transport.origin?'Configure the HTTPS collaboration listener to invite another browser.':'');
  client.onstate=state=>{publish.disabled=!state.source;};
  client.oninvite=code=>{client.element('code').textContent=transport.origin?transport.origin+'/#'+code:code;};
  const close=dialog.close;
  dialog.close=()=>{client.pause();close();$('#fCollaborate').focus();};
  dialog.querySelector('[data-close]').onclick=dialog.close;
  const select=async id=>{
    if(client.pending&&!confirm('Switch rooms? Your unsent draft remains on this device.')){choose.value=client.room;return;}
    region.hidden=!id;publish.disabled=true;
    if(id)await client.open(id);
    else client.pause();
  };
  const refresh=async id=>{
    const rooms=await send({action:'list'});
    choose.replaceChildren(new Option('Choose a room',''),...rooms.map(room=>new Option(room.workspace+' / '+(room.category?room.category+' / ':'')+(room.private_channel?'Private · ':'')+(room.announcements?'Announcements · ':'')+room.title,room.id)));
    choose.value=id||'';
  };
  choose.onchange=()=>select(choose.value).catch(error=>{status.textContent=error.message;});
  dialog.querySelector('[data-category]').onclick=async()=>{
    try{
      if(!client.room)throw Error('Select a channel first.');
      const room=client.room;
      const category=prompt('Channel category (blank removes it)',client.category||'');
      if(category===null)return;
      await send({action:'channel_category',room,category});
      client.documentSpace=null;await refresh(client.room);
    }catch(error){status.textContent=error.message;}
  };
  dialog.querySelector('[data-flows]').onclick=()=>client.room?roomWorkflows(client,transport.origin):toast('Choose a room.');
  dialog.querySelector("[data-directory]").onclick=()=>roomDirectory(client,refresh).catch(error=>status.textContent=error.message);
  dialog.querySelector('[data-read-chat]').onclick=()=>client.room?localReading({room:client.room}):toast('Choose a room.');
  dialog.querySelector("[data-minutes]").onclick=()=>meetingMinutes(client).catch(error=>status.textContent=error.message);
  publish.onclick=async()=>{
    try{
      if(client.pending)throw new Error('Wait for shared changes to sync before publishing.');
      if(!await confirmBox('Publish this room’s Markdown to the linked vault note?','Publish'))return;
      await flush();
      await client.request('publish');await loadTree();
      if(cur&&view==='note')await openNote(cur.path);
      status.textContent='Shared Markdown published.';
    }catch(error){status.textContent=error.message;}
  };
  dialog.querySelector('[data-personal]').onclick=async event=>{
    const button=event.currentTarget;
    button.disabled=true;
    try{
      const room=await send({action:'personal_meeting'});
      await refresh(room.id);await select(room.id);
    }catch(error){status.textContent=error.message;}
    finally{button.disabled=false;}
  };
  dialog.querySelector('[data-new]').onclick=async()=>{
    const setup=new ProjectEditor(null).form('new-collaboration-room','New collaboration room',`
      <label>Room title <input name="title" required maxlength="150"></label><label>Workspace <select name="space"><option value="">Create a workspace</option></select></label><label>New workspace name <input name="workspace" maxlength="150"></label>
      <label>Channel category <input name="category" maxlength="60"></label>
      <label>Channel posting <select name="posting"><option value="members">Member discussion</option><option value="announcements">Announcements · admins post</option></select></label>
      <label>Channel access <select name="visibility"><option value="workspace">Workspace members and invited guests</option><option value="private">Private · room invitations only</option></select></label>
      <p>Access mode is fixed at creation. Workspace invitations never grant access to private channels.</p>
      <label>Initial note <select name="path"></select></label>`,'Create room');
    const picker=setup.form.elements.path,spaces=setup.form.elements.space;
    try{
      const rooms=await send({action:'list'});
      for(const [id,title] of new Map(rooms.map(room=>[room.space,room.workspace])))spaces.add(new Option(title,id));
    }catch(error){setup.error.textContent=error.message;}
    spaces.onchange=()=>{setup.form.elements.workspace.closest('label').hidden=Boolean(spaces.value);};
    picker.replaceChildren(new Option('Blank shared note',''),...allNotes().slice(0,1000).map(note=>new Option(note.title,note.path)));
    if(cur){picker.value=cur.path;setup.form.elements.title.value=$('#title')?.value||'';}
    new ProjectEditor(null).submit(setup,async fields=>{
      await flush();
      const room=await send({action:'create',...Object.fromEntries(fields)});
      await refresh(room.id);await select(room.id);
    });
  };
  try{
    if(target){
      await refresh(target.room);await select(target.room);
      if(target.meeting){
        const chat=client.conversation;
        chat.targetMeeting=target;
        chat.focusMeeting();
      }
      if(target.message){
        const chat=client.conversation;
        chat.before=target.message+1;
        await chat.refresh();
        chat.feed.scrollTop=chat.feed.scrollHeight;
        chat.feed.scrollIntoView();
      }
    }else if(project){
      client.projectId=project.id;
      const room=channel?await send({action:'project_channel',project:project.id}):await send({action:'create',title:('Meeting · '+project.name).slice(0,150)});
      await refresh(room.id);
      if(!choose.value){choose.add(new Option(project.name,room.id));choose.value=room.id;}
      await select(room.id);
      if(channel)client.conversation.resourcesBox.open=true;
      client.element('conversation').scrollIntoView();
    }else await refresh();
  }
  catch(error){status.textContent=error.message;}
}
$('#fCollaborate').onclick=()=>openCollaboration().catch(error=>toast(error.message,4500));

function recordingLibrary(dialog,room){
  const get=q=>dialog.querySelector(q),panel=get('[data-library]'),items=get('[data-files]'),
    status=panel.querySelector('output'),days=get('[data-retain]'),media=get('video');
  const request=(action,fields={})=>api('/api/recordings',{room,action,...fields});
  const duration=()=>{
    const n=days.valueAsNumber;
    if(!Number.isInteger(n)||n<0||n>3650)throw Error('Choose 0–3650 days.');
    return n;
  };
  function button(label,fn){
    return RoomUI.button(label,async event=>{
      const control=event.currentTarget;
      control.disabled=true;
      try{await fn();}catch(error){status.textContent=error.message;}
      finally{control.disabled=false;}
    });
  }
  const job=(action,data)=>api('/api/background_jobs',{action,...data});
  function chapters(entry,id,url){
    const box=RoomUI.node('details'),rows=RoomUI.node('section');
    const title=RoomUI.node('input'),start=RoomUI.node('input'),end=RoomUI.node('input');
    title.maxLength=160;title.placeholder='Chapter title';title.setAttribute('aria-label','Chapter title');
    const stamp=ms=>{
      const two=n=>String(n).padStart(2,'0');
      return [Math.floor(ms/3600000),Math.floor(ms/60000)%60,Math.floor(ms/1000)%60].map(two).join(':')+'.'+String(ms%1000).padStart(3,'0');
    };
    const loaded=()=>media.getAttribute('src')===url&&media.readyState>=1;
    box.append(RoomUI.node('summary','Recording chapters'),title);
    for(const [field,label] of [[start,'Start'],[end,'End']]){
      field.type='number';field.min='0';field.step='.001';field.max='86400';
      const container=RoomUI.node('label',label+' (seconds) ');
      container.append(field);
      box.append(container,button('Use playback for '+label.toLowerCase(),()=>{
        if(!loaded())throw Error('Play this recording first.');
        field.value=media.currentTime.toFixed(3);
      }));
    }
    const render=chapters=>{
      rows.replaceChildren();
      for(const item of chapters){
        const line=RoomUI.node('p');
        line.append(button(stamp(item.start_ms)+' · '+item.title,async()=>{
          if(media.getAttribute('src')!==url)media.src=url;
          media.hidden=false;media.currentTime=item.start_ms/1000;await media.play();
        }),button('Delete chapter',async()=>{
          if(confirm('Delete '+item.title+'?'))render(await request('delete_chapter',{id,chapter:item.id}));
        }));
        rows.append(line);
      }
      if(chapters.length)rows.append(button('Export chapters',()=>{
        const cues=chapters.map(item=>stamp(item.start_ms)+' --> '+stamp(item.end_ms)+'\n'+
          item.title.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'));
        RoomUI.download('WEBVTT\n\n'+cues.join('\n\n')+'\n','chapters.vtt','text/vtt');
      }));
    };
    box.append(button('Add chapter',async()=>{
      if(!loaded())throw Error('Play this recording first to check the timing.');
      if(Number.isFinite(media.duration)&&end.valueAsNumber>media.duration+.001)throw Error('End exceeds recording duration.');
      render(await request('add_chapter',{id,title:title.value,start_ms:Math.round(start.valueAsNumber*1000),
        end_ms:Math.round(end.valueAsNumber*1000)}));
      title.value='';start.value=end.value;end.value='';
    }),rows);
    box.ontoggle=async()=>{
      if(box.open)try{render(await request('chapters',{id}));}catch(error){status.textContent=error.message;}
    };
    entry.append(box);
  }
  const timers=new Map();
  const monitor=async(row,output,entry,id)=>{
    if(!entry.isConnected)return;
    try{
      const info=await job('get',{id});
      if(!entry.isConnected)return;
      output.textContent=info.state+' · '+info.progress+'% · '+info.detail;
      if(['running','queued','cancelling'].includes(info.state)){
        timers.set(row.id,setTimeout(()=>monitor(row,output,entry,id),900));
        return;
      }
      store.set('caption-job-'+row.id,null);
      status.textContent='Transcription '+info.state+' · '+info.detail;
      await refresh();
    }catch(error){
      output.textContent=error.message;
      store.set('caption-job-'+row.id,null);
    }
  };
  const refresh=async()=>{
    const rows=await request('list');
    for(const timer of timers.values())clearTimeout(timer);
    timers.clear();
    items.replaceChildren();
    if(!rows.length)items.textContent='No imported recordings for this room.';
    for(const row of rows){
      const entry=RoomUI.node('article');
      const url='/api/recording_file?'+new URLSearchParams({room,id:row.id});
      const link=RoomUI.node('a','Download');link.href=url;link.download=row.name;
      entry.append(RoomUI.node('p',row.name+' · '+(row.size/1048576).toFixed(2)+' MiB · '+
        (row.expires?'Expires '+new Date(row.expires*1000).toLocaleString():'No expiry')),
        button('Play',async()=>{media.src=url;media.hidden=false;await media.play();}),link,
        button('Verify checksum',async()=>{const result=await request('verify',{id:row.id});status.textContent='Verified SHA-256 '+result.sha256;}),
        button('Apply retention',async()=>{
          const n=duration();
          if(!confirm(n?'Expire this recording in '+n+' days?':'Keep this recording until deleted?'))return;
          await request('retain',{id:row.id,days:n});await refresh();
        }),
        button('Delete recording',async()=>{
          if(!confirm('Permanently delete this imported copy?'))return;
          if(media.getAttribute('src')===url){media.pause();media.removeAttribute('src');media.load();media.hidden=true;}
          await request('delete',{id:row.id,confirmed:true});
          status.textContent='Recording removed';await refresh();
        }));
      chapters(entry,row.id,url);
      const sharing=RoomUI.node('details'),recipients=RoomUI.node('section');
      sharing.append(RoomUI.node('summary','Share recording with room members'),RoomUI.node('p','Only share with permission. Revocation stops future downloads. Saved copies remain.'),recipients);
      const grants=async()=>{
        const people=await request('recipients',{id:row.id});
        recipients.replaceChildren();
        if(!people.length)recipients.textContent='No active room members.';
        for(const member of people){
          const line=RoomUI.node('p',member.name+' · '+member.role+' · '+member.id+' ');
          const set=async hours=>{
            if(hours&&!confirm('Allow '+member.name+' to download this recording for '+hours+' hours or until recording expiry?'))return;
            await request('grant_recording',{id:row.id,member:member.id,hours});await grants();
          };
          if(member.until)line.append(RoomUI.node('span','Grant ends '+new Date(member.until*1000).toLocaleString()),button('Revoke download',()=>set(0)));
          else for(const hours of [1,24,168])line.append(button(hours+' h',()=>set(hours)));
          recipients.append(line);
        }
      };
      sharing.ontoggle=()=>{if(sharing.open)grants().catch(e=>recipients.textContent=e.message);};
      entry.append(sharing);
      if(row.speakers){
        entry.append(button('Remove speaker timeline',async()=>{
          if(!confirm('Remove microphone activity and names from this recording? Exported copies remain.'))return;
          await request('remove_speakers',{id:row.id,confirmed:true});await refresh();
        }));
      }else{
        const side=RoomUI.node('input');side.type='file';side.accept='.json';
        side.setAttribute('aria-label','Speaker timeline for '+row.name);
        entry.append(side,button('Attach speaker timeline',async()=>{
          const file=side.files[0];
          if(!file||file.size>1048576)throw Error('Choose a speaker JSON file up to 1 MiB.');
          let timeline;
          try{timeline=JSON.parse(await file.text());}catch{throw Error('Unreadable timeline JSON.');}
          await request('attach_speakers',{id:row.id,timeline});await refresh();
        }));
      }
      const jobKey='caption-job-'+row.id,active=store.get(jobKey,null);
      items.append(entry);
      if(active){
        const output=RoomUI.node('output');
        entry.append(output,button('Cancel transcription',()=>job('cancel',{id:active})));
        monitor(row,output,entry,active);
      }else{
        entry.append(button(row.captions?'Replace captions':'Transcribe locally',async()=>{
          if(!confirm('Confirm permission to process this recording locally and save captions with it. Existing captions will be replaced on success.'))return;
          const language=get('[data-speech-lang]').value.trim().toLowerCase();
          if(!/^(auto|[a-z]{2,3})$/.test(language))throw Error('Enter a language code such as en or auto.');
          const result=await job('enqueue',{kind:'transcription',payload:{room,id:row.id,language,translate:get('[data-translate]').checked}});
          store.set(jobKey,result.id);await refresh();
        }));
      }
      if(row.captions){
        const openCaptions=async speakers=>{
          const text=get('textarea');
          if(text.value&&!confirm('Replace the private meeting notes editor with these captions?'))return;
          const {vtt}=await request('captions',{id:row.id,speakers});
          text.value=vtt;text.dispatchEvent(new Event('input'));
          media.src=url;media.hidden=false;status.textContent=speakers?'Estimated microphone labels loaded. Noise or shared devices may misattribute speech.':'Timed captions loaded';
        };
        entry.append(button('Open captions',()=>openCaptions(false)));
        if(row.speakers)entry.append(button('Open with speaker labels',()=>openCaptions(true)));
        if(!active)entry.append(button('Delete captions',async()=>{
          if(!confirm('Delete stored captions? Previously exported copies and editor text remain.'))return;
          await request('remove_captions',{id:row.id,confirmed:true});await refresh();
        }));
      }
    }
  };
  panel.querySelector('[data-buttons]').append(button('Import selected recording',async()=>{
    const file=get('[data-media]').files[0];
    if(!file||file.size>512*1048576)throw Error('Choose a local WebM, MP4 or M4A file up to 512 MiB.');
    if(!confirm('Store a private copy in this notes root? Only import with permission.'))return;
    status.textContent='Importing…';
    const response=await fetch('/api/recording_import?'+new URLSearchParams({room,days:duration()}),
      {method:'POST',headers:{'X-Notes':'1','X-Recording-Name':encodeURIComponent(file.name)},body:file});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'Import failed.');
    status.textContent='Recording imported';await refresh();
  }),button('Refresh library',refresh));
  panel.ontoggle=()=>{if(panel.open)refresh().catch(error=>status.textContent=error.message);};
}

function transcriptReview(dialog,text,status){
  const get=q=>dialog.querySelector(q),media=get('video'),search=get('[data-find]'),matches=get('[data-matches]');
  let recordingsURL='',cues=[],track=null;
  const close=dialog.close;
  dialog.close=()=>{
    media.pause();
    if(recordingsURL)URL.revokeObjectURL(recordingsURL);
    close();
  };
  const seconds=stamp=>stamp.replace(',','.').split(':').reduce((v,n)=>60*v+Number(n),0);
  function display(){
    const term=search.value.trim().toLowerCase();
    const rows=cues.filter(c=>c.body.toLowerCase().includes(term));
    matches.replaceChildren(RoomUI.node('p',rows.length+' matching passages'));
    let next=0;
    const more=RoomUI.button('More passages',show);
    function show(){
      for(const cue of rows.slice(next,next+30)){
        const item=RoomUI.button((cue.stamp?cue.stamp+' · ':'')+cue.body.slice(0,160),()=>{
          text.focus();text.setSelectionRange(cue.offset,cue.offset+cue.body.length);
          if(cue.stamp&&media.readyState>=1)media.currentTime=cue.start;
        });
        matches.append(item);
      }
      next+=30;
      more.remove();if(next<rows.length)matches.append(more);
    }
    show();
  }
  function rebuild(){
    const source=text.value;
    cues=[];
    for(const block of source.matchAll(/[^\n]+(?:\n[^\n]+)*/g)){
      const match=block[0].match(/^(?:(?:\d{2,}:)?[0-5]\d:[0-5]\d[.,]\d{3})[ \t]+-->[ \t]+((?:\d{2,}:)?[0-5]\d:[0-5]\d[.,]\d{3})[^\n]*\n/m);
      const body=match?block[0].slice(match.index+match[0].length):block[0];
      if(!body||body.trim()==='WEBVTT')continue;
      const stamp=match?match[0].split(/\s/)[0]:'';
      cues.push({body,stamp,start:seconds(stamp),end:match?seconds(match[1]):0,offset:block.index+block[0].length-body.length});
    }
    const timed=cues.filter(c=>c.stamp&&c.end>c.start&&Number.isFinite(c.end)).sort((a,b)=>a.start-b.start);
    if(track)for(const cue of Array.from(track.cues||[]))track.removeCue(cue);
    if(window.VTTCue&&timed.length){
      track ||= media.addTextTrack('captions','Meeting transcript');
      for(const cue of timed)track.addCue(new VTTCue(cue.start,cue.end,cue.body));
      track.mode='showing';
    }
    for(const type of ['srt','vtt']){
      const button=get('[data-'+type+']');
      button.disabled=!timed.length;
      button.onclick=()=>{
        const stamp=value=>{
          const ms=Math.round(value*1000);
          const pair=n=>String(n).padStart(2,'0');
          return [Math.floor(ms/3600000),Math.floor(ms/60000)%60,Math.floor(ms/1000)%60].map(pair).join(':')+
            (type==='srt'?',':'.')+String(ms%1000).padStart(3,'0');
        };
        const body=timed.map((cue,i)=>(i+1)+'\n'+stamp(cue.start)+' --> '+stamp(cue.end)+'\n'+cue.body+'\n').join('\n');
        RoomUI.download((type==='vtt'?'WEBVTT\n\n':'')+body,'transcript.'+type,type==='vtt'?'text/vtt':'text/plain');
      };
    }
    display();
  }
  get('[data-media]').onchange=event=>{
    const file=event.target.files[0];
    if(!file)return;
    if(recordingsURL)URL.revokeObjectURL(recordingsURL);
    recordingsURL=URL.createObjectURL(file);
    media.hidden=false;media.src=recordingsURL;
  };
  media.onerror=()=>{status.textContent='This browser could not play that recording.';};
  const summary=get('[data-summary]');
  get('[data-summarize]').onclick=()=>{
    const unique=new Map(),frequency=new Map();
    for(const cue of cues){
      for(const part of cue.body.split(/\n|(?<=[.!?])\s+/)){
        const line=part.trim(),key=line.toLowerCase();
        if(!line||unique.has(key))continue;
        const words=new Set(key.match(/[\p{L}\p{N}]{3,}/gu)||[]);
        for(const word of words)frequency.set(word,(frequency.get(word)||0)+1);
        const important=/^(?:\[[^\]]+\]\s*)?(?:decision:|action(?: item)?:|todo:|[-*] +\[ \])/i.test(line);
        unique.set(key,{line,words,important,index:unique.size,stamp:cue.stamp});
      }
    }
    const entries=[...unique.values()];
    for(const row of entries){
      row.score=0;
      for(const word of row.words)row.score+=Math.log(frequency.get(word));
      row.score/=Math.sqrt(1+row.words.size);
    }
    const chosen=entries.sort((a,b)=>b.important-a.important||b.score-a.score||a.index-b.index)
      .slice(0,8).sort((a,b)=>a.index-b.index);
    summary.textContent=chosen.map(c=>'• '+(c.stamp?c.stamp+'  ':'')+c.line).join('\n');
    get('[data-save-summary]').hidden=!chosen.length;
    status.textContent=chosen.length?'Local excerpts selected. Review before saving.':'Add meeting notes first.';
  };
  search.oninput=display;
  rebuild();
  return rebuild;
}

async function meetingMinutes(client){
  if(!client.room||client.role!=='owner')throw Error('Open a room first.');
  const room=client.room;
  const dialog=overlay('meeting-minutes',`
    <header class="knowledge-head"><h2>Meeting notes and decisions</h2><button class="btn" data-close>Close</button></header>
    <label>Title <input data-title maxlength="120"></label>
    <label>Import local transcript <input type="file" accept=".txt,.vtt,.srt,.md"></label>
    <label>Private notes or transcript <textarea rows="10" maxlength="200000"></textarea></label>
    <details><summary>Search transcript and review recording</summary>
      <label>Local recording <input data-media type="file" accept="audio/*,video/*"></label>
      <video hidden controls playsinline width="360"></video>
      <details data-library><summary>Private recording library</summary>
        <p>Imported files are unencrypted on disk and may be included in full backups. Retention applies to this copy only.</p>
        <label>Speech language code <input data-speech-lang maxlength="4" value="en" placeholder="en or auto"></label>
      <label><input data-translate type="checkbox"> Translate speech into English (multilingual model required)</label>
      <p>Offline captions require a configured whisper.cpp model. Review machine-generated text before sharing.</p>
      <label>Keep for days from now (0 disables expiry) <input type="number" data-retain min="0" max="3650" value="30"></label>
        <div data-buttons></div><output role="status"></output><section data-files></section>
      </details>
      <label>Find passage <input data-find type="search"></label>
      <button class="btn" data-srt>Export SRT</button><button class="btn" data-vtt>Export WebVTT</button>
      <p>Import timed SRT or WebVTT above to enable caption export and playback seeking. Media stays on this device.</p>
      <section data-matches></section></details>
    <p>Start a line with Decision:, Action:, TODO: or - [ ] to extract a task. Add @name at the start to suggest an assignee.</p>
    <div class="project-toolbar"><button class="btn" data-extract>Find tasks</button>
      <button class="btn" data-note>Save to Knowledge</button><button class="btn" data-export>Export text</button></div>
    <button class="btn" data-summarize>Summarize locally</button>
    <pre data-summary style="white-space:pre-wrap" aria-live="polite"></pre>
    <button class="btn" hidden data-save-summary>Save summary to Knowledge</button>
    <label>Agile project <select></select></label>
    <div data-list></div><button class="btn pri" data-create disabled>Create selected tasks</button>
    <output role="status"></output>`,'project-editor');
  const get=q=>dialog.querySelector(q),text=get('textarea'),title=get('[data-title]'),status=get('.dlg > output'),
    list=get('[data-list]'),project=get('select'),create=get('[data-create]'),file=get('[type=file]');
  title.value=(client.element('title').textContent+' · '+projectDate()).slice(0,120);
  text.value=client.editor.value;
  let saved='',source='',rows=[];
  const bind=(node,fn)=>{node.onclick=async()=>{
    node.disabled=true;
    try{await fn();}catch(error){status.textContent=error.message;}
    finally{node.disabled=false;}
  };};
  recordingLibrary(dialog,room);
  const rebuild=transcriptReview(dialog,text,status);
  get('[data-close]').onclick=dialog.close;
  const reset=()=>{get('[data-summary]').textContent='';get('[data-save-summary]').hidden=true;rebuild();saved='';source='';list.replaceChildren();rows=[];create.disabled=true;};
  text.oninput=title.oninput=reset;
  file.onchange=async()=>{
    try{
      const input=file.files[0];
      if(!input)return;
      if(input.size>200000)throw Error('Choose a UTF-8 transcript up to 200 KB.');
      const body=await input.text();
      if(body.includes('\0'))throw Error('Choose a text transcript.');
      if(text.value&&!confirm('Replace the text in this private editor?'))return;
      text.value=body;reset();
    }catch(error){status.textContent=error.message;}
  };
  const saveNote=async summary=>{
    if(!summary&&saved){status.textContent='Already saved to '+saved;return;}
    if(!title.value.trim()||!text.value.trim())throw Error('Add a title and transcript first.');
    const heading=title.value.trim()+(summary?' · Summary':''),body=summary?get('[data-summary]').textContent:text.value;
    if(!body)throw Error('Generate a summary first.');
    await flush();
    const note=await api('/api/new_note',{folder:'Inbox'});
    const result=await api('/api/save',{path:note.path,content:heading+'\n\nRoom '+room+'\n\n'+body.split('\n').map(line=>'> '+line).join('\n')+'\n'});
    if(!summary&&text.value===body&&heading===title.value.trim())saved=result.path;
    await loadTree();status.textContent='Saved '+result.path;
  };
  bind(get('[data-note]'),()=>saveNote(false));
  bind(get('[data-save-summary]'),()=>saveNote(true));
  bind(get('[data-export]'),()=>downloadCanvasFile(new Blob([text.value],{type:'text/plain'}),'transcript.txt'));
  get('[data-extract]').onclick=()=>{
    source=text.value;rows=[];list.replaceChildren();
    for(const line of markdownProse(source)){
      const match=line.replace(/^\[(?:\d+ |Unattributed)[^\]]*\] +/,'').match(/^\s*(?:decision:|action(?: item)?:|todo:|[-*] +\[ \])\s*(?:@([\w.-]+)\s+)?(.+)$/i);
      if(!match)continue;
      const entry=RoomUI.node('div'),selected=RoomUI.node('input'),task=RoomUI.node('input'),person=RoomUI.node('input');
      selected.type='checkbox';selected.checked=true;selected.setAttribute('aria-label','Include task');
      task.maxLength=180;task.value=match[2].slice(0,180);task.setAttribute('aria-label','Task title');
      person.maxLength=100;person.value=match[1]||'';person.placeholder='Assignee';person.setAttribute('aria-label','Assignee');
      entry.className='project-toolbar';entry.append(selected,task,person);list.append(entry);
      rows.push({selected,task,person});
    }
    status.textContent=rows.length+' task candidates';create.disabled=!rows.length;
  };
  bind(create,async()=>{
    const tasks=rows.filter(row=>row.selected.checked).map(row=>({title:row.task.value,assignee:row.person.value}));
    if(!project.value||!tasks.length)throw Error('Choose a project and at least one task.');
    const result=await client.send({action:'decisions',room,project:Number(project.value),tasks,note:saved});
    status.textContent='Created '+result.created+' tasks · '+result.existing+' already linked';
  });
  const catalog=await api('/api/projects',{action:'list'});
  for(const p of catalog.projects)project.add(new Option(p.name,p.id,false,p.id===client.projectId));
  if(!catalog.projects.length)status.textContent='Create an Agile project to assign decisions.';
}

async function roomDirectory(client,refreshRooms){
  if(!client.room||client.role!=='owner')throw Error('Open a room first.');
  const room=client.room;
  const request=(action,data={})=>client.send({room,action,...data});
  const dialog=overlay('room-directory',`
    <header class="knowledge-head"><h2>Workspace access</h2><button class="btn" data-close>Close</button></header>
    <p>Policies apply to all rooms in this workspace. Restrictions invalidate incompatible invitations. Existing sessions retain their original expiry.</p>
    <button data-export-chat class="btn">Export this room’s chat</button>
    <div data-space-name></div>
    <details><summary>Vault package devices in this room</summary>
      <p>Request access with the isolated Vault CLI team-device command. Verify the full identifier independently before approval. Requests expire after 15 minutes. Approval lasts 30 days. Device credentials are portable, not hardware-bound. Revocation cannot erase previously downloaded copies.</p>
      <section data-package-devices></section>
    </details>
    <details><summary>Workspace retention and preservation holds</summary>
    <p>Retention covers channel and direct posts, meeting access logs, audience items, drawings and shared canvases. A hold freezes message edits and deletion and pauses these expiry rules. Recording retention is separate.</p>
    <section data-retention-rooms></section></details>
    <p data-current></p><p data-removals role="status"></p>
    <label><input type="checkbox" name="invites"> Allow guest invitations</label>
    <label><input type="checkbox" name="wide"> Allow workspace-wide invitations</label>
    <label>New session lifetime in hours <input type="number" name="hours" min="1" max="8760"></label>
    <label>Guest session limit <input type="number" name="limit" min="1" max="10000"></label>
    <div class="project-toolbar" data-actions></div><output role="status"></output>
    <details><summary>Private reports for this room</summary>
      <p>Review reports here. Use Guest memberships below to revoke access separately. Resolved reports expire after 90 days.</p>
      <section data-reports></section></details>
    <h3>Teams and project access</h3>
    <p>Teams span this workspace. Board grants apply only in the current room and show titles, priorities, assignments, points and due dates. Moving cards requires an editor or administrator session.</p>
    <section data-teams></section>
    <h3>Passkey and organization sign-ins</h3><section data-devices></section>
    <h3>Guest memberships</h3><p data-usage></p><label>Filter members by name, room or role <input data-find-member type="search" maxlength="100"></label><section data-members></section>
    <h3>Pending invitations</h3><section data-invitations></section>
    <details><summary>Workspace audit search</summary>
      <form data-audit-search><label>Actor, room or event <input data-audit-query maxlength="200"></label>
      <label>From (UTC) <input type="date" data-since></label><label>Through (UTC) <input type="date" data-through></label>
      <button class="btn">Search audit history</button></form>
      <p data-audit-count role="status"></p><button class="btn" data-audit-export disabled>Export loaded records</button>
      <section data-records></section><button class="btn" hidden data-earlier>Earlier records</button></details>
    <details><summary>Recent audit activity</summary><section data-audit></section></details>`,'project-editor');
  const get=q=>dialog.querySelector(q),out=get('output');
  get('[data-close]').onclick=dialog.close;
  let busy=false;
  function button(label,fn){
    return RoomUI.button(label,async()=>{
      if(busy)return;
      busy=true;
      try{await fn();await load();if(label==='Refresh')out.textContent='Directory refreshed';}
      catch(error){out.textContent=error.message;}
      finally{busy=false;}
    });
  }
  const auditForm=get('[data-audit-search]'),records=get('[data-records]'),older=get('[data-earlier]'),exportAudit=get('[data-audit-export]');
  let cursor,results=[],criteria;
  const filterMembers=()=>{
    const term=get('[data-find-member]').value.trim().toLowerCase();
    for(const row of get('[data-members]').children)row.hidden=!row.textContent.toLowerCase().includes(term);
  };
  get('[data-find-member]').oninput=filterMembers;
  const loadAudit=async append=>{
    if(busy)return;
    busy=true;
    try{
      let params=criteria;
      if(!append){
        const lower=get('[data-since]').valueAsNumber,upper=get('[data-through]').valueAsNumber;
        params={query:get('[data-audit-query]').value};
        if(Number.isFinite(lower))params.start=lower/1000;
        if(Number.isFinite(upper))params.end=upper/1000+86400;
      }
      const page=await request('audit_page',{...params,before:append?cursor:undefined});
      if(!append){results=[];records.replaceChildren();criteria=params;}
      results.push(...page.rows);
      for(const item of page.rows)records.append(RoomUI.node('p',new Date(item.time*1000).toISOString()+' · '+item.title+' · '+item.actor+' · '+item.action));
      cursor=page.next;older.hidden=!cursor;exportAudit.disabled=!results.length;
      get('[data-audit-count]').textContent=results.length+' entries loaded'+(cursor?' · more available':'');
    }catch(error){out.textContent=error.message;}finally{busy=false;}
  };
  auditForm.onsubmit=e=>{e.preventDefault();loadAudit(false);};
  older.onclick=()=>loadAudit(true);
  exportAudit.onclick=()=>{
    if(results.length&&confirm('Save loaded workspace audit records, including member names, as unencrypted JSON?'))
      RoomUI.download(JSON.stringify({criteria,records:results},null,2),'workspace-audit.json','application/json');
  };
  get('[data-export-chat]').onclick=async event=>{
    if(!confirm('Save an unencrypted ZIP of retained messages and chat attachments?'))return;
    const control=event.currentTarget;
    control.disabled=true;
    try{
      out.textContent='Preparing chat export…';
      const response=await fetch('/api/room_export?'+new URLSearchParams({room}),{method:'POST',headers:{'X-Notes':'1'}});
      if(!response.ok)throw Error((await response.json()).error||'Export failed');
      RoomUI.download(await response.blob(),'room-'+room+'.zip','application/zip');
      out.textContent='Download requested';
    }catch(error){out.textContent=error.message;}
    finally{control.disabled=false;}
  };
  const date=t=>t?new Date(t*1000).toLocaleString():'—';
  async function load(){
    const data=await request('directory'),p=data.policy;
    const packages=await request('package_devices'),deviceArea=get('[data-package-devices]');
    deviceArea.replaceChildren(RoomUI.node('p',packages.required?'Device approval enforced.':'Device approval optional.'),
      button(packages.required?'Make approval optional':'Require device approval',async()=>{
        if(!confirm(packages.required?'Allow members without approved devices to access team packages?':'Require an approved device in addition to team membership, including for existing clients?'))return;
        await request('package_gate',{previous:packages.required,enabled:!packages.required});
      }));
    deviceArea.append(RoomUI.node('p',packages.passkey?'Passkey sign-in required in the last hour.':'Passkey sign-in optional.'),
      button(packages.passkey?'Make passkey optional':'Require recent passkey',async()=>{
        if(!confirm(packages.passkey?'Remove passkey requirement for encrypted packages?':
            'Require a recent passkey for package operations? Existing users without enrolled keys will need a new invitation and team membership.'))return;
        await request('package_passkey',{previous:packages.passkey,enabled:!packages.passkey});
      }));
    for(const device of packages.devices){
      const row=RoomUI.node('p',device.label+' · '+device.name+' · '+device.id+' · '+(device.approved?'Approved':'Pending')+' until '+date(device.expires));
      if(!device.approved)row.append(button('Approve',async()=>{
        if(prompt('Enter the full ID provided by the device owner independently.')!==device.id)throw Error('Device ID mismatch.');
        await request('package_approve',{id:device.id});
      }));
      row.append(button(device.approved?'Revoke device':'Decline',async()=>{
        if(confirm('Invalidate this package credential?'))await request('package_revoke',{id:device.id});
      }));
      deviceArea.append(row);
    }
    const overview=await request('retention_overview'),section=get('[data-retention-rooms]');
    get('[data-space-name]').replaceChildren(RoomUI.node('strong',overview.title),button('Rename workspace',async()=>{
      const title=prompt('Workspace name',overview.title);
      if(title===null)return;
      await request('rename_space',{title,previous:overview.title});await refreshRooms?.(room);
    }));
    const choices=[];
    section.replaceChildren();
    for(const item of overview.rooms){
      const check=RoomUI.node('input'),label=RoomUI.node('label');
      check.type='checkbox';choices.push([check,item]);
      label.append(check,item.title+' · '+item.messages+' channel posts · '+item.direct+' direct posts · '+
        (item.days?item.days+' days':'no expiry')+(item.hold?' · preservation hold':''));
      section.append(label,RoomUI.node('br'));
    }
    const duration=RoomUI.node('input'),hold=RoomUI.node('input'),reason=RoomUI.node('input');
    duration.type='number';duration.min=0;duration.max=36500;hold.type='checkbox';reason.maxLength=200;
    for(const [field,title] of [[duration,'Days (0 keeps all)'],[hold,'Preserve messages and suspend expiry'],[reason,'Audit reason']]){
      const caption=RoomUI.node('label',title);caption.append(field);section.append(caption);
    }
    section.append(button('Apply to selected rooms',async()=>{
      const rooms=choices.filter(([check])=>check.checked).map(([,item])=>({id:item.id,days:item.days,hold:item.hold}));
      const days=duration.valueAsNumber;
      if(!rooms.length||!reason.value.trim()||!Number.isInteger(days)||!duration.checkValidity())throw Error('Select rooms, retention days and an audit reason.');
      const release=rooms.filter(r=>r.hold&&!hold.checked).length;
      if(!confirm('Change retention in '+rooms.length+' rooms? '+(release?'Release '+release+' holds. ':'')+
        (!hold.checked&&days?'Older data may be permanently deleted immediately.':'')))return;
      const result=await request('retention_batch',{rooms,days,hold:hold.checked,reason:reason.value});
      out.textContent='Updated '+result.updated+' rooms. Reopen affected channels before editing individual policies.';
    }));
    get('[data-removals]').textContent=data.removals.pending
      ? 'Meet access removals pending verification · '+data.removals.pending+' · retries after errors · '+data.removals.retrying
      : '';
    const reports=await request('reports'),queue=get('[data-reports]');
    queue.replaceChildren();
    if(!reports.length)queue.textContent='No reports';
    for(const report of reports){
      const row=RoomUI.node('article');
      row.append(RoomUI.node('strong',(report.name||'Former member')+' · '+report.reported.slice(0,10)),
        RoomUI.node('p',date(report.created)+' · '+report.kind+(report.message?' #'+report.message:'')+
          ' · reporter '+report.reporter.slice(0,10)),RoomUI.node('p',report.reason));
      if(report.resolved)row.append(RoomUI.node('p',report.decision+' · '+date(report.resolved)));
      else for(const decision of ['reviewed','dismissed'])row.append(button(decision==='reviewed'?'Mark reviewed':'Dismiss',
        ()=>request('resolve_report',{id:report.id,decision})));
      queue.append(row);
    }
    const {teams,boards}=await request('teams');
    const area=get('[data-teams]'),name=RoomUI.node('input');
    name.placeholder='Team name';name.maxLength=80;name.setAttribute('aria-label','Team name');
    area.replaceChildren(name,button('Create team',()=>request('create_team',{name:name.value})));
    if(data.oidc){
      area.append(RoomUI.node('p','Provisioning room ID · '+room));
      const section=RoomUI.node('details');
      section.innerHTML=`<summary>Grant organization sign-in to this room</summary>
        <label>Verified provider subject <input maxlength="255"></label>
        <label>Display name <input maxlength="80"></label>
        <label>Room role <select><option>viewer</option><option>commenter</option><option>editor</option></select></label>
        <p>One membership per provider subject. Access continues until revoked. Device sessions last up to 12 hours.</p>`;
      const [subject,display]=section.querySelectorAll('input');
      section.append(button('Provision account',()=>request('provision_oidc',{subject:subject.value,name:display.value,role:section.querySelector('select').value})));
      area.append(section);
    }
    for(const team of teams){
      const group=RoomUI.node('details');
      group.append(RoomUI.node('summary',team.name+' · '+team.members.length+' sessions'));
      group.append(RoomUI.node('p','Vault team '+team.id+' · '+(team.snapshot?'encrypted snapshot v'+team.snapshot:'no snapshot')+'. Use the standalone Vault CLI for team-join, team-list, team-publish and team-import. Removing a member cannot recall previously downloaded copies.'));
      for(const user of data.members){
        const included=team.members.includes(user.id);
        const row=RoomUI.node('p',user.name+' · '+user.title+' · '+user.id.slice(0,8)+' ');
        row.append(button(included?'Remove member':'Add member',()=>request('team_member',{team:team.id,member:user.id,enabled:!included})));
        group.append(row);
      }
      if(!boards.length)group.append(RoomUI.node('p','Create an Agile project to share a board.'));
      for(const board of boards){
        const label=RoomUI.node('label',board.name),picker=RoomUI.node('select');
        for(const [level,title] of [['none','Private'],['read','Read cards'],['move','Move cards']])picker.add(new Option(title,level));
        picker.value=team.grants[board.uid]||'none';
        label.append(picker,button('Apply access',()=>request('board_grant',{team:team.id,uid:board.uid,access:picker.value})));
        group.append(label);
      }
      group.append(button('Delete team',()=>confirm('Remove this team and all of its board grants?')&&request('delete_team',{team:team.id})));
      area.append(group);
    }
    get('[data-current]').textContent=p.configured?'Session expiry policy active.':'Legacy mode · sessions do not expire until a policy is saved for future joins.';
    get('[name=invites]').checked=!!p.allow_invites;get('[name=wide]').checked=!!p.allow_workspace;
    get('[name=hours]').value=p.lifetime;get('[name=limit]').value=p.member_limit;
    const roles=new Map();
    for(const member of data.members)roles.set(member.role,(roles.get(member.role)||0)+1);
    get('[data-usage]').textContent=data.members.length+' / '+p.member_limit+' guest memberships · '+data.devices.length+' device sessions · '+data.invitations.length+' invitations · '+[...roles].map(([role,n])=>role+' '+n).join(' · ');
    for(const key of ['members','devices','invitations','audit']){
      const section=get('[data-'+key+']');section.replaceChildren();
      if(!data[key].length)section.textContent='No entries';
      for(const item of data[key]){
        const line=RoomUI.node('p',item.title+' · ');
        if(key==='audit')line.append(date(item.time)+' · '+item.actor+' · '+item.action);
        else if(key==='devices'){
          line.append(item.name+' · '+item.method+' · '+item.id.slice(0,10)+' · signed in '+date(item.issued)+' · expires '+date(item.expires),
            button('Sign out device',()=>confirm('End this session only? The member can sign in again.')&&request('end_device',{id:item.id})));
        }else if(key==='members'){
          line.append((item.provisioned==null?'':item.provisioned?'SCIM · ':'SCIM suspended · ')+item.name+' · '+item.id.slice(0,10)+' · '+item.role+' · '+item.scope+' · last seen '+date(item.seen)+' · expires '+date(item.expires),
            button('Revoke',()=>confirm('Revoke this membership and all associated sign-ins?')&&request('end_sessions',{id:item.id})));
          if(item.provisioned==null){
            const role=RoomUI.node('select');role.setAttribute('aria-label','New role for '+item.name);
            for(const value of ['viewer','commenter','editor','admin'])role.add(new Option(value,value));
            role.value=item.role;
            line.append(role,button('Change role',async()=>{
              if(role.value===item.role||!confirm('Grant '+role.value+' rights to '+item.name+' at '+item.scope+' scope?'))return;
              await request('directory_role',{id:item.id,previous:item.role,role:role.value});
            }));
          }
        }else line.append(item.role+' · '+item.scope+' · '+item.remaining+' remaining · expires '+date(item.expiry),
          button('Cancel invite',()=>request('cancel_invite',{id:item.id})));
        section.append(line);
      }
    }
    filterMembers();
  }
  try{
    await load();
    get('[data-actions]').append(button('Save policy',async()=>{
      if(!confirm('Apply these settings to the whole workspace?'))return;
      await request('space_policy',{allow_invites:get('[name=invites]').checked,allow_workspace:get('[name=wide]').checked,
        lifetime:+get('[name=hours]').value,member_limit:+get('[name=limit]').value});
      out.textContent='Access policy saved';
    }),button('Refresh',()=>out.textContent='Refreshing directory…'),button('Revoke all guest access',async()=>{
      if(confirm('End every guest session and cancel all pending invitations in this workspace?'))
        await request('end_sessions',{id:'all'});
    }));
  }catch(error){out.textContent=error.message;}
}

function roomWorkflows(client,origin){
  const room=client.room;
  const dialog=overlay('room-workflows',`
    <header class="knowledge-head"><h2>Room automations</h2><button class="btn sm" data-close>Close</button></header>
    <p>Automations post as bots with commenter permissions. Room posting limits apply. Pausing cancels pending replies. Missed timer runs are combined when the server restarts.</p>
    <form class="project-form-fields">
      <label>Bot name <input required maxlength="60" name="bot"></label>
      <label>Trigger <select name="kind"><option value="reply">Message contains text</option>
      <option value="timer">Recurring message</option>
      <option value="project">Agile · shared project totals</option>
      <option value="agenda">Meet · next 24 hours when scheduled</option><option value="webhook">Incoming HTTPS webhook</option></select></label>
      <section data-reply><label>Contains <input name="pattern" maxlength="150"></label></section>
      <section data-timer><label>First post in local time <input name="due" type="datetime-local"></label>
        <label>Every (minutes) <input name="period" type="number" min="5" max="525600" value="1440"></label></section>
      <label data-body>Message to send <textarea name="body" rows="4" maxlength="4000"></textarea></label>
      <button class="btn pri" type="submit">Create automation</button>
    </form>
    <details data-instructions><summary>Webhook integration</summary><p data-endpoint></p>
      <p>Send a JSON POST with Content-Type application/json and Authorization Bearer followed by the token. Use a unique event ID. Repeat the identical payload to retry delivery.</p>
      <code>{"id":"event-123","text":"Deployment completed"}</code>
    </details>
    <output role="status"></output><div data-secret></div><section data-list></section>`,'project-editor');
  const get=q=>dialog.querySelector(q),form=get('form'),f=form.elements;
  const feedback=get('output'),secret=get('[data-secret]'),list=get('[data-list]');
  const request=(action,data={})=>client.send({action,room,...data});
  const hide=()=>secret.replaceChildren();
  const close=dialog.close;
  let timer;
  dialog.close=()=>{clearTimeout(timer);hide();close();};
  get('[data-close]').onclick=dialog.close;
  get('[data-endpoint]').textContent=origin?origin+'/hooks/message':'Enable the HTTPS collaboration listener to receive webhooks.';
  const show=token=>{
    hide();clearTimeout(timer);
    if(!token||!dialog.isConnected)return;
    const field=projectNode('input');field.type='password';field.readOnly=true;
    field.autocomplete='off';field.value=token;field.setAttribute('aria-label','New webhook token');
    secret.append(projectNode('p','Save the token securely. It cannot be retrieved and disappears in 60 seconds.'),
      field,projectButton('Reveal or hide',()=>field.type=field.type==='password'?'text':'password'),
      projectButton('Dismiss',hide));
    timer=setTimeout(hide,60000);
  };
  const choose=()=>{
    const kind=f.kind.value;
    for(const key of ['reply','timer','body']){
      const section=get('[data-'+key+']');
      section.hidden=key==='body'?!['reply','timer'].includes(kind):
        key==='timer'?!['timer','agenda','project'].includes(kind):kind!==key;
      for(const control of section.querySelectorAll('input,textarea')){
        control.disabled=section.hidden;control.required=!section.hidden;
      }
    }
    get('[data-instructions]').open=kind==='webhook';
  };
  f.kind.onchange=choose;choose();
  const date=value=>value?new Date(value*1000).toLocaleString():'never';
  const refresh=async()=>{
    const flows=await request('workflows');
    list.replaceChildren(projectNode('h3',flows.length+' room automations'));
    for(const item of flows){
      const row=projectNode('article'),buttons=projectNode('div',null,'project-toolbar');
      row.append(projectNode('strong',item.name+' · '+item.kind+(item.enabled?'':' · paused')),
        projectNode('p','Last post '+date(item.last_run)+' · '+item.pending+' queued replies'));
      if(item.pattern)row.append(projectNode('p','When a message contains “'+item.pattern+'”'));
      if(item.due)row.append(projectNode('p','Every '+item.period+' minutes · next '+date(item.due)));
      if(item.body)row.append(projectNode('p',item.body));
      if(item.failure)row.append(projectNode('p',item.failure));
      const change=(label,action)=>projectButton(label,async e=>{
        if(!confirm(label+' for '+item.name+'?'))return;
        const button=e.currentTarget;button.disabled=true;
        try{
          const result=await request('change_workflow',{id:item.id,version:item.version,change:action});
          show(result.token);await refresh();feedback.textContent='Automation updated.';
        }catch(error){feedback.textContent=error.message;}
        finally{button.disabled=false;}
      });
      buttons.append(item.enabled?change('Pause','pause'):change('Resume','resume'));
      if(item.kind==='webhook')buttons.append(change('Rotate and revoke old token','rotate'));
      buttons.append(change('Remove','remove'));row.append(buttons);list.append(row);
    }
  };
  const reload=()=>refresh().catch(error=>feedback.textContent=error.message);
  list.before(projectButton('Refresh status',reload));
  form.onsubmit=async event=>{
    event.preventDefault();
    const button=form.querySelector('button');button.disabled=true;
    try{
      const result=await request('add_workflow',{name:f.bot.value,kind:f.kind.value,body:f.body.value,
        pattern:f.pattern.value,due:Date.parse(f.due.value)/1000,period:f.period.valueAsNumber});
      show(result.token);form.reset();choose();feedback.textContent='Automation created.';await refresh();
    }catch(error){feedback.textContent=error.message;}
    finally{button.disabled=false;}
  };
  reload();
}

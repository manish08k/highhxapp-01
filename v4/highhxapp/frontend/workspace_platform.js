/* Workspace-facing services for the native shell and ordinary browsers. */
const WorkspacePlatform={
  get native(){return Boolean(window.webkit?.messageHandlers?.jot);},
  shortcuts:{
    refresh(){if(WorkspacePlatform.native)post({type:'getHotkey'});},
    set(key,mods){if(WorkspacePlatform.native)post({type:'setHotkey',key,mods});},
    fallback(on){if(WorkspacePlatform.native)post({type:'setFallback',on});}
  },
  window:{
    quick(){if(WorkspacePlatform.native)post({type:'showQuick'});else quickCapture();},
    share(content){
      if(WorkspacePlatform.native)post({type:'shareMarkdown',content});
      else if(navigator.share)return navigator.share({text:content});
      else return WorkspacePlatform.clipboard.write(content);
    }
  },
  clipboard:{
    write(text){
      if(!navigator.clipboard?.writeText)throw new Error('Clipboard access is unavailable.');
      return navigator.clipboard.writeText(text);
    },
    read(){
      if(!navigator.clipboard?.readText)throw new Error('Clipboard access is unavailable.');
      return navigator.clipboard.readText();
    }
  },
  auth:{
    lock(){
      if(WorkspacePlatform.native){post({type:'lockWorkspace'});return Promise.resolve();}
      return api('/api/end_session',{}).then(()=>location.reload());
    }
  },
  update:{
    check(){return api('/api/update_check');},
    install(){return api('/api/update_install',{});},
    rollback(){return api('/api/update_rollback',{confirmed:true});}
  }
};

// Only invalidation categories cross window boundaries. Subscribers re-read
// through their own authenticated session, never through the sender's.
const WorkspaceEvents=(()=>{
  const target=new EventTarget();
  const topics=new Set(['documents','projects','productivity','collaboration']);
  const documents=new Set(['save','move','delete_note','new_note','duplicate_note','restore','restore_version','context_note','rename_folder','delete_folder']);
  const writes={
    projects:new Set(['watch_seen','edit','save_task','delete_task','bulk_update','delete_project','reschedule_tasks','plan_task','receive_tasks','delete_sprint','delete_milestone','import_issue_csv','create','update','delete','create_task','update_task','move_task','add_task','task','comment','milestone','sprint']),
    productivity:new Set(['notification_read','planner_save','planner_toggle','planner_delete','reminder_save','reminder_delete','save','delete','create','update','complete']),
    collaboration:new Set(['send','edit','delete','mark_read','schedule','cancel_meeting','create','share_progress','add_workflow','schedule_post'])
  };
  let channel;
  function notify(topic){
    if(topics.has(topic))target.dispatchEvent(new CustomEvent('changed',{detail:topic}));
  }
  try{
    channel=new BroadcastChannel('highhx-workspace-v1');
    channel.onmessage=e=>notify(e.data);
  }catch{/* A single-window WebView can disable BroadcastChannel. */}
  return Object.freeze({
    committed(path,data){
      if(!data||!path.startsWith('/api/'))return;
      const name=path.slice(5);
      const topic=documents.has(name)?'documents':Object.hasOwn(writes,name)&&writes[name].has(data.action)?name:null;
      if(!topic)return;
      notify(topic);
      try{channel?.postMessage(topic);}catch{/* Local delivery already succeeded. */}
    },
    subscribe(fn){
      target.addEventListener('changed',fn);
      return ()=>target.removeEventListener('changed',fn);
    }
  });
})();

/* Persist open-note paths separately from the editor's current document state. */
let noteTabs = store.get('noteTabs', []);
let switchingTab = false;
let lockedTabs=new Set(store.get('lockedTabs',[]).filter(path=>noteTabs.includes(path)));

function remapNoteTabs(replace) {
  const remapped=new Map(noteTabs.map(p=>[p,replace(p)]));
  lockedTabs=new Set([...lockedTabs].map(p=>remapped.get(p)).filter(Boolean));
  store.set('lockedTabs',[...lockedTabs]);
  noteTabs = [...new Set([...remapped.values()].filter(Boolean))];
  store.set('noteTabs', noteTabs);
  renderNoteTabs();
}

function replaceNoteTab(from, to) {
  remapNoteTabs(path => path === from ? to : path);
}
function rememberNoteTab(path) {
  if (!noteTabs.includes(path)) noteTabs.push(path);
  store.set('noteTabs', noteTabs);
}

function moveNoteTab(path,index) {
  const start=noteTabs.indexOf(path);
  if(start===-1||index<0||index>=noteTabs.length||start===index)return;
  noteTabs.splice(start,1);noteTabs.splice(index,0,path);
  store.set('noteTabs',noteTabs);
  renderNoteTabs();
}

function renderNoteTabs() {
  const nav = $('#note-tabs');
  nav.replaceChildren();
  nav.hidden = !noteTabs.length || (view !== 'note' && view !== 'empty');
  if (nav.hidden) return;
  noteTabs.forEach(path => {
    const title = noteBy(path)?.title || leafName(path).replace(/\.md$/i, '');
    const group = document.createElement('div');
    group.className = 'note-tab';
    group.dataset.tabPath=path;
    group.draggable=true;
    const format='application/x-highhx-note-tab';
    group.ondragstart=event=>{event.dataTransfer.setData(format,path);event.dataTransfer.effectAllowed='move';};
    group.ondragover=event=>{if(event.dataTransfer.types.includes(format))event.preventDefault();};
    group.ondrop=event=>{
      if(!event.dataTransfer.types.includes(format))return;
      event.preventDefault();moveNoteTab(event.dataTransfer.getData(format),noteTabs.indexOf(path));
    };
    const open = document.createElement('button');
    open.type = 'button';
    open.textContent = title;
    open.title = path;
    if (cur?.path === path) {
      open.setAttribute('aria-current', 'page');
      group.classList.add('current');
    }
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = '×';
    close.setAttribute('aria-label', 'Close ' + title);
    open.onclick = () => switchNoteTab(path, false);
    open.oncontextmenu=event=>{
      event.preventDefault();
      const others=()=>noteTabs.filter(p=>p!==path&&!lockedTabs.has(p));
      const keep=async right=>{
        await switchNoteTab(path,false);
        if(cur?.path!==path)return;
        const idx=noteTabs.indexOf(path);
        remapNoteTabs(p=>p===path||lockedTabs.has(p)||(right&&noteTabs.indexOf(p)<idx)?p:null);
      };
      menu(event.clientX,event.clientY,[
        {label:'Open Markdown editor',run:async()=>{await switchNoteTab(path,false);if(cur?.path===path)openMarkdownSource();}},
        {label:lockedTabs.has(path)?'Unpin tab':'Pin tab',run:()=>pin.click()},
        {label:'Move to first',run:()=>moveNoteTab(path,0)},
        {label:'Move to last',run:()=>moveNoteTab(path,noteTabs.length-1)},
        ...(others().length?[{label:'Close other unpinned tabs',run:()=>keep(false)},
          {label:'Close unpinned tabs to the right',run:()=>keep(true)}]:[]),
      ]);
    };
    group.onauxclick=event=>{if(event.button===1){event.preventDefault();switchNoteTab(path,true);}};
    open.onkeydown=event=>{
      if(!event.altKey||!['ArrowLeft','ArrowRight'].includes(event.key))return;
      event.preventDefault();
      moveNoteTab(path,noteTabs.indexOf(path)+(event.key==='ArrowLeft'?-1:1));
      [...nav.children].find(item=>item.dataset.tabPath===path)?.firstElementChild.focus();
    };
    close.onclick = () => switchNoteTab(path, true);
    const pin=document.createElement('button');
    pin.type='button';pin.textContent=lockedTabs.has(path)?'★':'☆';
    pin.setAttribute('aria-label',(lockedTabs.has(path)?'Unpin tab ':'Pin tab ')+title);
    pin.setAttribute('aria-pressed',String(lockedTabs.has(path)));
    pin.onclick=()=>{
      if(lockedTabs.has(path))lockedTabs.delete(path);else lockedTabs.add(path);
      store.set('lockedTabs',[...lockedTabs]);renderNoteTabs();
      [...nav.children].find(n=>n.dataset.tabPath===path)?.children[1].focus();
    };
    close.disabled=lockedTabs.has(path);
    group.append(open,pin,close);
    nav.append(group);
  });
}

async function switchNoteTab(path, close) {
  if (switchingTab || (close&&lockedTabs.has(path))) return;
  switchingTab = true;
  try {
    if (!close) {
      await openNote(path);
      return;
    }
    if (cur?.path !== path) {
      remapNoteTabs(tab => tab === path ? null : tab);
      return;
    }
    await flush();
    if (dirty || cur?.hold) return;
    const neighbors = noteTabs;
    const next = neighbors[neighbors.indexOf(path) + 1] || neighbors[neighbors.indexOf(path) - 1];
    remapNoteTabs(tab => tab === path ? null : tab);
    if (next) await openNote(next);
    else { await leaveCurrent(); cur = null; showMain('empty'); renderTree(); }
  } finally {
    switchingTab = false;
  }
}

$('#fPeriod').onclick = event => {
  const rect = event.currentTarget.getBoundingClientRect();
  menu(rect.left, rect.top, [
    { label: 'Favorites and bookmarks…', run: noteCollections },
    { label: 'Calendar notes and journals…', run: journalBrowser },
    { label: 'This week', run: () => openPeriodic('week') },
    { label: 'This month', run: () => openPeriodic('month') },
    '-', {head:'Tab layouts'}, ...tabLayouts(),
  ]);
};

async function openPeriodic(period) {
  try {
    await flush();
    if (dirty || cur?.hold) return;
    const result = await api('/api/periodic', { period });
    expandFolder(parentFolder(result.path));
    await loadTree();
    await openNote(result.path);
  } catch (error) {
    toast(error.message);
  }
}

function tabLayouts(){
  const layouts=store.get('saved-tab-layouts',[]);
  const restore=async row=>{
    await flush();if(dirty||cur?.hold)return;
    const found=row.paths.filter(p=>noteBy(p));
    if(!found.length){toast('No saved notes remain in this workspace.');return;}
    noteTabs=found;lockedTabs=new Set(row.pins.filter(p=>found.includes(p)));
    store.set('noteTabs',noteTabs);store.set('lockedTabs',[...lockedTabs]);
    renderNoteTabs();await openNote(found.includes(row.current)?row.current:found[0]);
    if(found.length!==row.paths.length)toast('Some saved notes are unavailable.');
  };
  return [
    {label:'Save open tabs as layout…',run:async()=>{
      await flush();if(dirty||cur?.hold||!noteTabs.length)return;
      const name=(await promptBox('Tab layout name','','Save'))?.trim();
      if(!name||name.length>100){if(name)toast('Use a name up to 100 characters.');return;}
      if(layouts.some(l=>l.name===name)&&!await confirmBox('Replace this tab layout?','Replace'))return;
      const next=[{name,paths:[...noteTabs],pins:[...lockedTabs],current:cur?.path},...layouts.filter(l=>l.name!==name)];
      if(!store.set('saved-tab-layouts',next))toast('Could not save layout.');
    }},
    ...layouts.map(row=>({label:'Restore '+row.name,run:()=>restore(row)})),
    ...layouts.map(row=>({label:'Forget '+row.name,run:async()=>{
      if(await confirmBox('Forget layout '+row.name+'? Notes will be kept.','Forget'))
        if(!store.set('saved-tab-layouts',layouts.filter(l=>l.name!==row.name)))toast('Could not remove layout.');
    }}))
  ];
}

function journalBrowser(){
  const dialog=overlay('calendar-journal',`
    <h2>Calendar notes</h2>
    <div class="project-toolbar">
      <button type="button" class="btn sm" data-prev>Previous</button>
      <label>Date <input type="date" min="1000-01-01" max="9998-12-31"></label>
      <button type="button" class="btn sm" data-next>Next</button>
      <button type="button" class="btn sm" data-today>Today</button>
    </div>
    <label>Note series <select data-period><option value="day">Daily</option><option value="week">ISO week</option>
      <option value="month">Monthly</option><option value="journal">Journal</option></select></label>
    <section data-calendar></section>
    <label>Template for new entries <select data-template><option value="">Series default</option></select></label>
    <label><input type="checkbox" data-carry> Copy open tasks from the previous daily note</label>
    <p>Templates support {{date}}, {{title}}, {{week}}, {{month}}, {{monday}} and {{sunday}}. Existing files stay unchanged.</p>
    <output role="status"></output>
    <div class="btns"><button class="btn" data-close>Close</button><button class="btn pri" data-open>Open or create</button></div>
    `,'project-editor');
  const get=q=>dialog.querySelector(q),date=get('[type=date]'),period=get('[data-period]'),calendar=get('[data-calendar]');
  const carry=get('[data-carry]'),template=get('[data-template]'),feedback=get('output'),open=get('[data-open]');
  const notes=allNotes(),paths=new Set(notes.map(n=>n.path));
  const folders={day:'Daily',week:'Weekly',month:'Monthly',journal:'Journal'};
  const daily=new Set(notes.filter(n=>n.folder==='Daily').map(n=>n.path.slice(6,16)));
  for(const item of TEMPLATES)template.add(new Option(item.name,'builtin:'+item.name));
  for(const note of notes.filter(n=>/^Templates(?:\/|$)/i.test(n.folder)||n.path===cur?.path))
    template.add(new Option(note.path,'note:'+note.path));
  date.value=dkey(new Date());
  const keyFor=day=>{
    if(period.value==='month')return dkey(day).slice(0,7);
    if(period.value!=='week')return dkey(day);
    const thursday=new Date(Date.UTC(day.getFullYear(),day.getMonth(),day.getDate()));
    thursday.setUTCDate(thursday.getUTCDate()+3-(thursday.getUTCDay()+6)%7);
    const year=thursday.getUTCFullYear();
    const week=1+Math.floor((thursday-Date.UTC(year,0,1))/604800000);
    return year+'-W'+String(week).padStart(2,'0');
  };
  const chosen=()=>new Date(date.value+'T12:00:00');
  const bounds=()=>date.value&&date.checkValidity();
  let anchor=chosen().getDate();
  function render(){
    calendar.replaceChildren();
    open.disabled=!bounds();
    if(open.disabled){feedback.textContent='Choose a valid date.';return;}
    const current=chosen(),key=keyFor(current);
    const exists=day=>period.value==='day'?daily.has(dkey(day)):paths.has(folders[period.value]+'/'+keyFor(day)+'.md');
    carry.parentElement.hidden=period.value!=='day';
    template.disabled=carry.disabled=exists(current);
    feedback.textContent=(exists(current)?'Open ':'Create ')+folders[period.value]+' / '+key;
    const grid=RoomUI.node('div');
    grid.style.cssText='display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:3px';
    for(const name of ['Mo','Tu','We','Th','Fr','Sa','Su'])grid.append(RoomUI.node('small',name));
    const day=new Date(current);day.setDate(1);
    while(day.getMonth()===current.getMonth()){
      const value=dkey(day),found=exists(day);
      const button=RoomUI.button(day.getDate()+(found?' •':''),()=>{
        date.value=value;date.onchange();calendar.querySelector('[aria-current="date"]')?.focus();
      });
      button.style.gridColumn=String((day.getDay()+6)%7+1);
      button.setAttribute('aria-label',value+(found?' · existing note':' · no note'));
      if(value===date.value){button.classList.add('pri');button.setAttribute('aria-current','date');}
      grid.append(button);day.setDate(day.getDate()+1);
    }
    calendar.append(RoomUI.node('p',current.toLocaleDateString([],{month:'long',year:'numeric'})+' · dots indicate existing notes'),grid);
  }
  date.onchange=()=>{if(bounds())anchor=chosen().getDate();render();};
  period.onchange=()=>{carry.checked=period.value==='day'&&date.value===dkey(new Date());render();};
  const step=delta=>{
    if(!bounds())return;
    const day=chosen();
    if(period.value==='month'){
      day.setDate(1);day.setMonth(day.getMonth()+delta);
      day.setDate(Math.min(anchor,new Date(day.getFullYear(),day.getMonth()+1,0).getDate()));
    }else day.setDate(day.getDate()+delta*(period.value==='week'?7:1));
    if(day.getFullYear()<1000||day.getFullYear()>9998)return;
    date.value=dkey(day);carry.checked=false;render();
  };
  get('[data-prev]').onclick=()=>step(-1);get('[data-next]').onclick=()=>step(1);
  get('[data-today]').onclick=()=>{date.value=dkey(new Date());date.onchange();};
  get('[data-close]').onclick=dialog.close;
  open.onclick=async()=>{
    if(!bounds())return;
    const data={date:date.value,period:period.value,carry:period.value==='day'&&carry.checked};
    const source=template.disabled?'':template.value;
    open.disabled=true;
    try{
      await flush();
      if(dirty||cur?.hold)throw Error('Resolve current note changes first.');
      if(source.startsWith('builtin:'))data.template=TEMPLATES.find(t=>t.name===source.slice(8)).body;
      if(source.startsWith('note:')){
        const note=await api('/api/note?path='+encodeURIComponent(source.slice(5)));
        data.template=note.content.split('\n').slice(1).join('\n');
      }
      if(!dialog.isConnected)return;
      const result=await api('/api/periodic',data);
      expandFolder(parentFolder(result.path));await loadTree();dialog.close();await openNote(result.path);
    }catch(error){feedback.textContent=error.message;}
    finally{open.disabled=false;}
  };
  period.onchange();date.focus();
}

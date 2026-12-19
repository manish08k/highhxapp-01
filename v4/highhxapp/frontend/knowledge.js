/* Share wikilink resolution between the graph, note previews and relationship panels. */
const linkKey = title => title.trim().toLowerCase().replace(/\.md$/, '');

function noteAliases(note) {
  const aliases = note?.props?.aliases;
  return (Array.isArray(aliases) ? aliases : typeof aliases === 'string' ? aliases.split(',') : [])
    .filter(alias => typeof alias === 'string' && alias.trim()).map(alias => alias.trim());
}

function relationshipIndex(notes) {
  const names = new Map(), paths = new Map();
  for (const note of notes) {
    paths.set(linkKey(note.path), note);
    for (const name of new Set([note.title, ...noteAliases(note)].map(linkKey))) {
      if (!names.has(name)) names.set(name, []);
      names.get(name).push(note);
    }
  }
  const resolve = (title, folder) => {
    const key = linkKey(title.split(/[|#]/, 1)[0]);
    if (!key) return null;
    const matches = names.get(key) || [];
    const nearby = matches.filter(note => note.folder === folder);
    if(key.startsWith('/'))return paths.get(key.slice(1))||null;
    if(key.startsWith('./')||key.startsWith('../')){
      const parts=folder?folder.split('/'):[];
      for(const bit of key.split('/')){
        if(bit==='..'){if(!parts.length)return null;parts.pop();}
        else if(bit&&bit!=='.')parts.push(bit);
      }
      return paths.get(linkKey(parts.join('/')))||null;
    }
    return paths.get(linkKey(folder + '/' + key)) || paths.get(key)
      || (nearby.length === 1 ? nearby[0] : matches.length === 1 ? matches[0] : null);
  };
  const edges = [], broken = new Set(),missing=new Map();
  const unresolved=(note,value)=>{
    broken.add(note.path);
    if(!missing.has(note.path))missing.set(note.path,new Set());
    missing.get(note.path).add(value);
  };
  for (const note of notes) {
    const targets = new Set();
    for (const line of markdownProse(note.text)) {
      for (const link of line.matchAll(/(?<!\\)\[\[([^\]\n]+)\]\]/g)) {
        const target = resolve(link[1], note.folder);
        if(!target&&!link[1].startsWith('#'))unresolved(note,link[1]);
        if (target && target.path !== note.path) targets.add(target.path);
      }
      for(const link of line.matchAll(/(?<!!)\[[^\]]*\]\(([^)]+\.md)(?:#[^)]*)?\)/gi)){
        if(/^[a-z]+:|^\/\//i.test(link[1]))continue;
        try{
          const base='https://local.invalid/'+note.path.split('/').map(encodeURIComponent).join('/');
          const path=decodeURIComponent(new URL(link[1],base).pathname.slice(1));
          const target=paths.get(linkKey(path));
          if(!target)unresolved(note,link[1]);
          else if(target.path!==note.path)targets.add(target.path);
        }catch{unresolved(note,link[1]);}
      }
    }
    for (const to of targets) edges.push([note.path, to]);
  }
  return { notes, resolve, edges, broken, missing };
}

function* markdownProse(source) {
  let fence = null;
  for (const line of source.split('\n')) {
    const marker = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/);
    if (marker) {
      if (!fence) fence = marker[1];
      else if (marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].trim()) fence = null;
    } else if (!fence) {
      yield line.replace(/(`+).*?\1/g, '');
    }
  }
}

let relationTree, cachedRelations;
function noteRelations() {
  if (relationTree !== D) {
    relationTree = D;
    cachedRelations = relationshipIndex(allNotes());
  }
  return cachedRelations;
}

function unlinkedMentions(notes, path, title) {
  if (!title) return [];
  const names = [title, ...noteAliases(noteBy(path))];
  const escapePattern = term => [...term].map(c => '+*?.^$()[]{}|\\'.includes(c) ? '\\' + c : c).join('');
  const pattern = new RegExp('(?:^|[^\\p{L}\\p{N}_])(?:' + names.map(escapePattern).join('|')
    + ')(?=$|[^\\p{L}\\p{N}_])', 'iu');
  return notes.filter(note => {
    if (note.path === path) return false;
    for (const line of markdownProse(note.text)) {
      if (pattern.test(line.replace(/\[\[[^\]]+\]\]|\[[^\]]*\]\([^)]*\)/g, ' '))) return true;
    }
    return false;
  });
}

async function editNoteAliases() {
  if (!cur || D.role === 'view') return;
  const path = cur.path;
  const value = await promptBox('Note aliases, separated by commas', noteAliases(cur).join(', '), 'Save', true);
  if (value === null || cur?.path !== path) return;
  try {
    await flush();
    if (dirty || cur?.hold || cur?.path !== path) return;
    const aliases = [...new Set(value.split(',').map(alias => alias.trim()).filter(Boolean))];
    const result = await api('/api/props', { path, props: { aliases: aliases.length ? aliases : null } });
    if (cur?.path === path) { cur.props = result.props; cur.mtime = result.mtime; }
    await loadTree();
  } catch (error) {
    toast(error.message);
  }
}

function openKnowledgeGraph(initialPath = '') {
  if ($('#knowledge')) return;
  const dialog = overlay('knowledge', `
    <header class="knowledge-head"><h2 id="knowledge-title">Knowledge graph</h2>
      <button class="btn sm" data-close>Close</button></header>
    <div class="knowledge-filters">
      <label>Folder <select aria-label="Folder" data-folder><option value="">All folders</option></select></label>
      <label>Tag <input data-tag placeholder="e.g. research"></label>
      <label>Property <input data-property placeholder="e.g. status=done"></label>
      <label>Diagnostics <select data-check><option value="">All</option><option value="orphans">Orphans</option><option value="broken">Broken links</option><option value="copies">Duplicate content</option></select></label>
      <label>Find notes <input data-query type="search" maxlength="200" placeholder="Title, path or text"></label>
      <label>Sort <select data-sort><option value="path">Path</option><option value="title">Title</option><option value="links">Most connections</option><option value="size">Longest text</option></select></label>
      <label>Group <select data-group><option value="">None</option><option value="folder">Folder</option><option value="tag">First tag</option></select></label>
      <label>Local links <select data-direction><option value="both">Both directions</option><option value="in">Backlinks</option><option value="out">Outgoing</option></select></label>
      <label>Hops <select data-depth><option>1</option><option>2</option><option>3</option><option>4</option></select></label>
      <button class="btn sm" data-export-graph>Export filtered graph</button>
      <label>Link opacity <input data-opacity type="range" min="5" max="100" value="50"></label>
      <button class="btn sm" data-insights>Knowledge dashboard</button>
      <button class="btn sm" data-study>Review cards</button>
      <button class="btn sm" data-overview aria-pressed="false">Whole graph</button>
      <button class="btn sm" data-suggest aria-pressed="false">Suggest related notes</button>
      <button class="btn sm" data-global>Show all notes</button>
    </div>
    <div class="knowledge-body"><div class="knowledge-stage"><canvas aria-hidden="true"></canvas></div>
      <div class="knowledge-list"></div></div>
    <footer class="knowledge-footer">
      <p class="knowledge-status" aria-live="polite"></p>
      <button class="btn sm" data-previous>Previous graph page</button>
      <button class="btn sm" data-next>Next graph page</button>
    </footer>`, 'knowledge-dialog');
  const frame = dialog.querySelector('.dlg');
  frame.setAttribute('role', 'dialog');
  frame.setAttribute('aria-modal', 'true');
  frame.setAttribute('aria-labelledby', 'knowledge-title');
  const close = dialog.querySelector('[data-close]');
  const folder = dialog.querySelector('[data-folder]');
  const tag = dialog.querySelector('[data-tag]');
  const property = dialog.querySelector('[data-property]');
  const global = dialog.querySelector('[data-global]');
  const stage = dialog.querySelector('.knowledge-stage');
  const canvas = stage.querySelector('canvas');
  const links = dialog.querySelector('.knowledge-list');
  const status = dialog.querySelector('.knowledge-status');
  const previousPage=dialog.querySelector('[data-previous]');
  const nextPage=dialog.querySelector('[data-next]');
  const overview=dialog.querySelector('[data-overview]');
  const pageSize=80;
  let allPages=false;
  overview.onclick=()=>{allPages=!allPages;draw();};
  let localPath=initialPath, page=0;
  const { notes: indexedNotes, edges, broken, missing } = noteRelations();
  const direction=dialog.querySelector('[data-direction]'),depth=dialog.querySelector('[data-depth]');
  const incoming=new Map(),outgoing=new Map();
  for(const [a,b] of edges){
    if(!outgoing.has(a))outgoing.set(a,[]);
    if(!incoming.has(b))incoming.set(b,[]);
    outgoing.get(a).push(b);incoming.get(b).push(a);
  }
  const query=dialog.querySelector('[data-query]'),sort=dialog.querySelector('[data-sort]'),
    group=dialog.querySelector('[data-group]'),opacity=dialog.querySelector('[data-opacity]');
  const degree=new Map();
  for(const edge of edges)for(const path of edge)degree.set(path,(degree.get(path)||0)+1);
  const groupOf=n=>group.value==='folder'?(n.folder||'Root'):group.value==='tag'?(n.tags[0]||'Untagged'):'';
  const connected=new Set(edges.flat()),copies=new Set(),seen=new Map();
  for(const note of indexedNotes){
    if(!note.text.trim())continue;
    const content=note.bodyHash||note.text;
    if(seen.has(content)){copies.add(note.path);copies.add(seen.get(content));}
    else seen.set(content,note.path);
  }
  const check=dialog.querySelector('[data-check]'),study=dialog.querySelector('[data-study]');
  study.hidden=Boolean(D.role&&D.role!=='owner');
  study.onclick=()=>openStudyDeck();
  dialog.querySelector('[data-insights]').onclick=()=>{
    const board=overlay('knowledge-dashboard','<header class="knowledge-head"><h2>Knowledge dashboard</h2><button class="btn" data-close>Close</button></header><section></section>','project-editor');
    board.querySelector('[data-close]').onclick=board.close;
    const body=board.querySelector('section');
    const recent=notes.slice().sort((a,b)=>b.mtime-a.mtime);
    const tags=new Map(),todo=[],weeks=new Map();
    for(const note of recent){
      for(const tag of note.tags)tags.set(tag,1+(tags.get(tag)||0));
      if(Array.from(markdownProse(note.text)).some(line=>/^\s*[-*+]\s+\[ \]\s+/.test(line)))todo.push(note);
      const age=Math.floor((Date.now()/1000-note.mtime)/604800);
      if(age>=0&&age<4)weeks.set(age,(weeks.get(age)||0)+1);
    }
    body.append(RoomUI.node('p',notes.length+' notes · '+edges.length+' links · '+tags.size+' tags'));
    for(const [value,label,n] of [['orphans','Unlinked',notes.filter(n=>!connected.has(n.path)).length],
      ['broken','Broken links',broken.size],['copies','Duplicate content',copies.size]]){
      body.append(RoomUI.button(label+' · '+n,()=>{
        board.close();localPath='';suggestionSource='';tag.value=folder.value=property.value=query.value='';check.value=value;applyFilters();
      }));
    }
    body.append(RoomUI.node('h3','Last edit by week'));
    for(let i=0;i<4;i++){
      const value=weeks.get(i)||0,bar=RoomUI.node('progress');bar.max=notes.length||1;bar.value=value;
      const label=RoomUI.node('label',(i*7)+'–'+(i*7+6)+' days ago · '+value+' ');label.append(bar);body.append(label);
    }
    body.append(RoomUI.node('h3','Frequent tags'));
    for(const [key,n] of [...tags].sort((a,b)=>b[1]-a[1]).slice(0,20))body.append(RoomUI.button('#'+key+' · '+n,()=>{
      board.close();localPath='';suggestionSource='';check.value=folder.value=property.value=query.value='';tag.value=key;applyFilters();
    }));
    for(const [title,rows] of [['Open checklists',todo],['Recently edited',recent]]){
      const section=RoomUI.node('details');section.append(RoomUI.node('summary',title+' · '+rows.length));
      let offset=0;
      const more=RoomUI.button('Show more',display);
      function display(){
        more.remove();
        for(const note of rows.slice(offset,offset+20))section.append(RoomUI.button(note.path,()=>{board.close();dialog.close();openNote(note.path);}));
        offset+=20;if(offset<rows.length)section.append(more);
      }
      display();body.append(section);
    }
    if(!study.hidden){
      const stats=RoomUI.node('output','Loading study history…');
      body.append(RoomUI.node('h3','Spaced review'),stats,RoomUI.button('Start review',()=>{board.close();openStudyDeck();}));
      api('/api/study',{action:'dashboard'}).then(row=>{
        stats.textContent=row.total+' cards · '+row.new+' new · '+row.due+' due · '+row.upcoming+' due in the next week. Last 30 days · '+
          ['again','hard','good','easy'].map(g=>g+' '+(row.grades[g]||0)).join(' · ');
      }).catch(e=>stats.textContent=e.message);
    }
  };
  const notes = [...indexedNotes].sort((a, b) => a.path.localeCompare(b.path));
  for (const name of new Set(notes.map(note => note.folder))) folder.add(new Option(name, name));

  const suggest=dialog.querySelector('[data-suggest]');
  let suggestionSource='',suggestions=new Map();
  const tokens=note=>new Set((note.title+' '+note.text.slice(0,24000)).normalize('NFKC')
    .toLowerCase().match(/[\p{L}\p{N}]{4,}/gu)||[]);
  suggest.onclick=()=>{
    if(suggestionSource===localPath){suggestionSource='';draw();return;}
    const focus=notes.find(n=>n.path===localPath);
    if(!focus)return;
    const terms=tokens(focus),counts=new Map(),matches=new Map();
    const linked=new Set();
    for(const [a,b] of edges){
      if(a===localPath)linked.add(b);
      if(b===localPath)linked.add(a);
    }
    for(const note of notes){
      const shared=[];
      for(const word of tokens(note))if(terms.has(word)){
        counts.set(word,(counts.get(word)||0)+1);shared.push(word);
      }
      if(shared.length>=2&&note.path!==localPath&&!linked.has(note.path))matches.set(note.path,shared);
    }
    suggestions=new Map();
    for(const [path,shared] of matches){
      const terms=shared.filter(w=>counts.get(w)<=Math.max(2,notes.length/3))
        .sort((a,b)=>counts.get(a)-counts.get(b)).slice(0,8);
      if(terms.length>=2)suggestions.set(path,{terms,score:terms.reduce((v,w)=>v+Math.log((notes.length+1)/counts.get(w)),0)});
    }
    suggestionSource=localPath;page=0;draw();
  };

  function draw() {
    const [key, ...values] = property.value.trim().split('=');
    const expected = values.join('=').trim().toLowerCase();
    if(suggestionSource!==localPath)suggestionSource='';
    const suggesting=Boolean(suggestionSource);
    suggest.hidden=!localPath;
    suggest.textContent=suggesting?'Show linked notes':'Suggest related notes';
    suggest.setAttribute('aria-pressed',String(suggesting));
    direction.disabled=depth.disabled=!localPath||suggesting;
    const neighbors=new Set([localPath]);
    let frontier=[localPath];
    for(let hop=0;hop<Number(depth.value)&&frontier.length;hop++){
      const next=[];
      for(const path of frontier){
        for(const index of [incoming,outgoing]){
          if(index===incoming&&direction.value==='out'||index===outgoing&&direction.value==='in')continue;
          for(const target of index.get(path)||[])if(!neighbors.has(target)){
            neighbors.add(target);next.push(target);
          }
        }
      }
      frontier=next;
    }
    const matchTag = tag.value.trim().toLowerCase().replace(/^#/, '');
    const term=query.value.trim().toLowerCase();
    const filtered = notes.filter(note => {
      if(term&&![note.title,note.path,note.text].some(s=>s.toLowerCase().includes(term)))return false;
      if(check.value==='orphans'&&connected.has(note.path))return false;
      if(check.value==='broken'&&!broken.has(note.path))return false;
      if(check.value==='copies'&&!copies.has(note.path))return false;
      const props = note.props || {};
      return (suggesting?suggestions.has(note.path):(!localPath || neighbors.has(note.path)))
        && (!folder.value || note.folder === folder.value)
        && (!matchTag || note.tags.includes(matchTag))
        && (!key || (Object.hasOwn(props, key.trim()) &&
                    (!values.length || String(props[key.trim()]).toLowerCase() === expected)));
    });
    if(suggesting)filtered.sort((a,b)=>suggestions.get(b.path).score-suggestions.get(a.path).score);
    if(!suggesting&&sort.value!=='path')filtered.sort((a,b)=>sort.value==='links'?(degree.get(b.path)||0)-(degree.get(a.path)||0):
      sort.value==='size'?b.text.length-a.text.length:a.title.localeCompare(b.title));
    if(group.value)filtered.sort((a,b)=>groupOf(a).localeCompare(groupOf(b)));
    dialog.querySelector('[data-export-graph]').onclick=()=>{
      const selected=new Set(filtered.map(n=>n.path));
      const graph={nodes:filtered.map(n=>({path:n.path,title:n.title,missing:[...(missing.get(n.path)||[])]})),
        edges:edges.filter(([from,to])=>selected.has(from)&&selected.has(to)).map(([from,to])=>({from,to}))};
      downloadCanvasFile(new Blob([JSON.stringify(graph,null,2)],{type:'application/json'}),'knowledge-graph.json');
    };
    const pageCount=Math.max(1,Math.ceil(filtered.length/pageSize));
    page=Math.min(page,pageCount-1);
    const shown=filtered.slice(page*pageSize,(page+1)*pageSize);
    overview.hidden=pageCount===1;
    overview.setAttribute('aria-pressed',String(allPages));
    overview.textContent=allPages?'Page graph':'Whole graph';
    previousPage.hidden=nextPage.hidden=pageCount===1;
    previousPage.disabled=page===0;
    nextPage.disabled=page===pageCount-1;
    const box = stage.getBoundingClientRect(), scale = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.round(box.width * scale));
    canvas.height = Math.max(1, Math.round(box.height * scale));
    const context = canvas.getContext('2d');
    context.scale(scale, scale);
    context.strokeStyle = getComputedStyle(stage).getPropertyValue('--mute').trim();
    context.globalAlpha = Number(opacity.value)/100;
    const positions = new Map();
    for (const node of stage.querySelectorAll('button')) node.remove();
    links.replaceChildren();
    const entire=allPages&&pageCount>1;
    const nodes=entire?filtered:shown;
    const pagePaths=new Set(shown.map(note=>note.path));
    const select=note=>{localPath=note.path;page=0;draw();global.focus();};
    canvas.onclick=null;
    canvas.style.cursor='';
    if(entire){
      canvas.style.cursor='crosshair';
      canvas.onclick=event=>{
        let distance=100,nearest;
        for(const note of nodes){
          const [x,y]=positions.get(note.path);
          const d=(x-event.offsetX)**2+(y-event.offsetY)**2;
          if(d<distance){distance=d;nearest=note;}
        }
        if(nearest)select(nearest);
      };
    }
    nodes.forEach((note,index)=>{
      if(entire){
        const radius=Math.sqrt((index+0.5)/nodes.length)*0.46,angle=index*2.39996323;
        positions.set(note.path,[box.width*(0.5+radius*Math.cos(angle)),box.height*(0.5+radius*Math.sin(angle))]);
        if(!pagePaths.has(note.path))return;
      }
      const angle = 2 * Math.PI * index / Math.max(1, shown.length) - Math.PI / 2;
      const x = box.width / 2 + (shown.length === 1 ? 0 : Math.cos(angle) * box.width * 0.42);
      const y = box.height / 2 + (shown.length === 1 ? 0 : Math.sin(angle) * box.height * 0.40);
      if(!entire)positions.set(note.path, [x, y]);
      const node = document.createElement('button');
      node.className = 'knowledge-node';
      node.style.left = positions.get(note.path)[0] + 'px';
      node.style.top = positions.get(note.path)[1] + 'px';
      if(group.value){
        let hue=0;for(const char of groupOf(note))hue=(hue*31+char.charCodeAt(0))%360;
        node.style.backgroundColor='hsl('+hue+' 58% 46%)';
      }
      node.title = note.path;
      node.setAttribute('aria-label', 'Focus graph on ' + note.title);
      const row = document.createElement('button');
      row.className = 'btn sm';
      row.textContent = note.title+(suggesting?' · '+suggestions.get(note.path).terms.slice(0,4).join(', '):'');
      row.title = note.path;
      node.onclick=()=>select(note);
      row.onclick = () => { dialog.close(); openNote(note.path); };
      stage.append(node);
      if(group.value&&(!index||groupOf(nodes[index-1])!==groupOf(note)||note===shown[0])){
        const heading=document.createElement('strong');heading.textContent=groupOf(note);links.append(heading);
      }
      if(sort.value==='links')row.textContent+=' · '+(degree.get(note.path)||0)+' connections';
      links.append(row);
      if(check.value==='broken')for(const ref of missing.get(note.path)||[])
        links.append(RoomUI.node('small','Unresolved · '+ref));
      if(check.value==='copies')links.append(RoomUI.node('small',note.path));
    });
    let count = 0;
    for (const [from, to] of edges) {
      if (!positions.has(from) || !positions.has(to)) continue;
      context.beginPath();
      context.moveTo(...positions.get(from));
      context.lineTo(...positions.get(to));
      context.stroke();
      count++;
    }
    if(entire){
      context.globalAlpha=0.82;
      context.fillStyle=getComputedStyle(stage).color;
      for(const [path,[x,y]] of positions)if(!pagePaths.has(path))context.fillRect(x-2,y-2,4,4);
    }
    const local = notes.find(note => note.path === localPath);
    status.textContent = (local ? local.title + ' · ' : '')
      + (entire?'Whole graph · list shows ':'') + shown.length + ' of ' + filtered.length + ' notes · ' + count + (entire?' links across all pages':' links')
      + (pageCount>1?' on page '+(page+1)+' of '+pageCount:'');
    if(suggesting)status.textContent+=' · Unlinked notes sharing at least two uncommon terms';
    global.hidden = !localPath;
  }
  const trigger = document.activeElement;
  const observer = new ResizeObserver(draw);
  observer.observe(stage);
  const closeOverlay = dialog.close;
  dialog.close = () => { observer.disconnect(); closeOverlay(); trigger?.focus(); };
  close.onclick = dialog.close;
  const applyFilters=()=>{page=0;draw();};
  global.onclick=()=>{localPath='';applyFilters();close.focus();};
  previousPage.onclick=()=>{page--;draw();if(previousPage.disabled)nextPage.focus();};
  nextPage.onclick=()=>{page++;draw();if(nextPage.disabled)previousPage.focus();};
  opacity.oninput=draw;
  direction.onchange=depth.onchange=query.oninput=sort.onchange=group.onchange=check.onchange=folder.onchange=tag.oninput=property.oninput=applyFilters;
  draw();
  close.focus();
}

$('#fGraph').onclick = () => openKnowledgeGraph();
$('#bGraph').onclick = () => { if (cur) openKnowledgeGraph(cur.path); };

async function openStudyDeck(){
  if($('#study-deck'))return;
  const dialog=overlay('study-deck',`<header class="knowledge-head"><h2>Spaced review</h2>
    <button class="btn" data-close>Close</button></header>
    <p>Add a line to a Markdown note using “Q: Question :: Answer”. Identical cards share a schedule.</p>
    <div data-card></div><output role="status"></output>`,'');
  const body=dialog.querySelector('[data-card]'),status=dialog.querySelector('output');
  dialog.querySelector('[data-close]').onclick=dialog.close;
  let deck=[],busy=false;
  function show(){
    body.replaceChildren();
    if(!deck.length){
      body.append(RoomUI.node('p','No more cards in this session.'),RoomUI.button('Refresh deck',load));
      return;
    }
    const card=deck[0];
    const reveal=RoomUI.button('Show answer',()=>{
      reveal.remove();body.append(RoomUI.node('p',card.answer));
      for(const grade of ['again','hard','good','easy']){
        body.append(RoomUI.button(grade,async()=>{
          if(busy)return;
          busy=true;
          try{
            const result=await api('/api/study',{action:'rate',id:card.id,revision:card.revision,grade});
            status.textContent='Next review '+new Date(result.due*1000).toLocaleString();
            deck.shift();show();
          }catch(error){status.textContent=error.message;body.replaceChildren(RoomUI.button('Reload deck',load));}
          finally{busy=false;}
        }));
      }
      body.querySelector('button').focus();
    });
    body.append(RoomUI.node('small',card.path+' · '+deck.length+' left'),RoomUI.node('h3',card.question),reveal);
    reveal.focus();
  }
  async function load(){
    status.textContent='Reading cards…';
    try{await flush();deck=await api('/api/study',{action:'due'});status.textContent='';show();}
    catch(error){status.textContent=error.message;}
  }
  await load();
}

async function openNoteTasks(){
  if(!cur||D.role&&D.role!=='owner')return;
  try{
    await flush();if(dirty||cur?.hold||!cur)return;
    const path=cur.path,request=(action,fields={})=>api('/api/projects',{action,path,...fields});
    const [tasks,catalog]=await Promise.all([request('note_tasks'),request('list')]);
    if(!catalog.projects.length)throw Error('Create an Agile project first.');
    const dialog=overlay('note-task-picker','<header class="knowledge-head"><h2>Send open tasks to Agile</h2><button class="btn" data-close>Close</button></header><p>Uses unchecked Markdown boxes, TODO and Action lines outside code fences. Identical tasks from the same note are linked once per project.</p><label>Project <select></select></label><section></section><output role="status"></output>','project-editor');
    dialog.querySelector('[data-close]').onclick=dialog.close;
    const project=dialog.querySelector('select'),list=dialog.querySelector('section'),status=dialog.querySelector('output');
    for(const row of catalog.projects)project.add(new Option(row.name,row.id));
    if(!tasks.items.length){status.textContent='No open tasks found.';return;}
    for(const task of tasks.items){
      const line=RoomUI.node('div'),check=RoomUI.node('input'),label=RoomUI.node('label');
      check.type='checkbox';check.value=task.line;
      check.disabled=Array.from(task.title).length>180||Array.from(task.assignee).length>100;
      label.append(check,' '+task.line+' · '+(task.assignee?'@'+task.assignee+' ':'')+task.title+(check.disabled?' (shorten in note)':''));
      line.append(label);list.append(line);
    }
    list.after(highhButton('Create linked Agile tasks',async()=>{
      const lines=Array.from(list.querySelectorAll('input:checked'),node=>Number(node.value));
      const result=await request('import_note_tasks',{version:tasks.version,lines,project:Number(project.value)});
      status.textContent=result.created+' created · '+result.existing+' previously linked';
    }));
  }catch(error){toast(error.message);}
}

async function localReading(target){
  const dialog=overlay('local-reading',`<h2>Read locally</h2>
    <p data-scope></p><label>Question or search <input type="search" maxlength="500"></label>
    <div class="project-toolbar"></div><output role="status"></output><article></article>
    <button class="btn sm" data-close>Close</button>`,'project-editor');
  const status=dialog.querySelector('output'),input=dialog.querySelector('input'),results=dialog.querySelector('article');
  const bar=dialog.querySelector('.project-toolbar');
  dialog.querySelector('[data-close]').onclick=dialog.close;
  dialog.querySelector('[data-scope]').textContent=target.room?'Latest 100 visible room messages. Direct messages are excluded.':target.path;
  try{
    if(target.path){await flush();if(dirty||cur?.hold||target.path!==cur?.path)throw Error('Save and reopen this note first.');}
    const options=await api('/api/local_reading',{action:'options'});
    const generate=projectNode('input');generate.type='checkbox';
    if(options.chat){
      const label=projectNode('label',' Generate an answer from excerpts with the configured local model');label.prepend(generate);bar.append(label);
    }
    const folder=projectNode('select');
    if(options.semantic&&!target.room){
      folder.setAttribute('aria-label','Semantic search folder');folder.add(new Option('All note folders',''));
      for(const row of D.folders)folder.add(new Option(row.name,row.name));
      bar.append(folder);
    }
    const run=async action=>{
      const controls=[...bar.querySelectorAll('button')];
      for(const button of controls)button.disabled=true;
      results.replaceChildren();status.textContent='Reading locally…';
      try{
        const data=await api('/api/local_reading',{...target,action,folder:folder.value,query:input.value.trim(),generate:generate.checked});
        if(!dialog.isConnected)return;
        status.textContent=!data.sources.length?'No relevant passages found.':data.answer?'Generated locally. Check the source excerpts.':action==='semantic'?'Closest passages':'Ranked excerpts from the source';
        if(data.answer)results.append(projectNode('p',data.answer));
        for(const [label,text] of data.sources){
          const title=action==='semantic'?projectButton(label,()=>{dialog.close();openNote(label);}):projectNode('strong',label);
          results.append(title,projectNode('p',text));
        }
      }catch(error){status.textContent=error.message;}
      finally{for(const button of controls)button.disabled=false;}
    };
    bar.append(projectButton('Summarize',()=>run('summary')),projectButton('Find answer',()=>run('answer')));
    if(options.semantic&&!target.room)bar.append(projectButton('Semantic search',()=>run('semantic')));
    input.onkeydown=event=>{if(event.key==='Enter'&&!bar.querySelector('button:disabled'))run('answer');};
    if(!options.chat)status.textContent='Extractive mode. Optional local generation uses llama-cpp-python and HIGHHX_CHAT_GGUF. For semantic search configure HIGHHX_EMBED_GGUF.';
    input.focus();
  }catch(error){status.textContent=error.message;}
}

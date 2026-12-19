/* Obsidian-style heading and explicit block anchors in portable Markdown. */
function splitNoteReference(value) {
  const [name, ...anchor] = value.split('|', 1)[0].split('#');
  return { name: name.trim(), anchor: anchor.join('#').trim() };
}

function locateNoteFragment(content, anchor) {
  if (!anchor) return content;
  const lines = content.split('\n');
  const headings = [];
  let fence = '';
  let block = -1;
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index];
    const marker = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/);
    if (marker) {
      if (!fence) fence = marker[1];
      else if (marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].trim()) fence = '';
      continue;
    }
    if (fence) continue;
    const heading = line.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/);
    if (heading) headings.push({ index, depth: heading[1].length, title: heading[2] });
    if (anchor[0] === '^' && line.match(/(?:^|\s)\^([\w-]+)\s*$/)?.[1] === anchor.slice(1)) {
      block = index;
      break;
    }
  }
  if (anchor[0] === '^') {
    if (block < 0) return null;
    const lastLine = lines[block].replace(/(?:^|\s)\^[\w-]+\s*$/, '');
    if (lastLine.trim()) return lastLine;
    let end = block;
    while (end > 0 && !lines[end - 1].trim()) end--;
    let start = end;
    while (start > 0 && lines[start - 1].trim()) start--;
    return lines.slice(start, end).join('\n');
  }
  const index = headings.findIndex(heading => linkKey(heading.title) === linkKey(anchor));
  if (index < 0) return null;
  const start = headings[index];
  const stop = headings.slice(index + 1).find(heading => heading.depth <= start.depth);
  return lines.slice(start.index, stop?.index ?? lines.length).join('\n');
}

function resolveNoteReference(reference, origin) {
  const { name, anchor } = splitNoteReference(reference);
  const note = name ? noteRelations().resolve(name, parentFolder(origin)) : noteBy(origin);
  return { note, name, anchor };
}

async function jumpToNoteAnchor(path, anchor) {
  await openNote(path);
  if (cur?.path !== path || !anchor) return;
  const normalize = text => text.trim().toLocaleLowerCase();
  const host = $('#blocks');
  const target = anchor.startsWith('^')
    ? [...host.querySelectorAll('[data-block-anchor]')].find(node => node.dataset.blockAnchor === anchor.slice(1))
    : [...host.querySelectorAll('h1,h2,h3,h4,h5,h6')].find(node => normalize(node.textContent) === normalize(anchor));
  if (target) target.scrollIntoView({ block: 'start' });
  else toast('The referenced heading or block is missing');
}

function hydrateNoteEmbeds(host, origin, chain = new Set([origin]), remaining = { count: 24 }) {
  for(const link of host.querySelectorAll('a.local-markdown[data-md-path]')){
    link.onclick=event=>{
      event.preventDefault();event.stopPropagation();
      try{
        const base='https://local.invalid/'+origin.split('/').map(encodeURIComponent).join('/');
        const target=new URL(link.dataset.mdPath,base);
        if(target.origin!=='https://local.invalid'||target.search)throw Error('Invalid note link.');
        const relative=decodeURIComponent(target.pathname.slice(1));
        const note=noteBy(relative)||noteRelations().notes.find(n=>linkKey(n.path)===linkKey(relative));
        if(!note)throw Error('Referenced note was not found.');
        jumpToNoteAnchor(note.path,decodeURIComponent(target.hash.slice(1))).catch(error=>toast(error.message));
      }catch(error){toast(error.message);}
    };
  }
  const pending=[];
  const nodes = [...host.querySelectorAll('.note-embed[data-ref]')];
  for (const node of nodes) {
    if (node.hasAttribute('data-sync')) { wireSyncedBlock(node,origin); continue; }
    if (node.dataset.ref.startsWith('database:')) { hydrateDatabaseEmbed(node,node.dataset.ref); continue; }
    if (node.dataset.ref.startsWith('query:')) { hydrateQueryEmbed(node,node.dataset.ref); continue; }
    if (node.dataset.ref.startsWith('workbook:')) { hydrateWorkbookChart(node,node.dataset.ref); continue; }
    const { note, anchor } = resolveNoteReference(node.dataset.ref, origin);
    const content = node.querySelector('.note-embed-body');
    if (!note) { content.textContent = 'Referenced note was not found'; node.querySelector('a').removeAttribute('href'); continue; }
    node.querySelector('a').onclick = async event => {
      event.preventDefault();
      event.stopPropagation();
      await jumpToNoteAnchor(note.path, anchor);
    };
    if (chain.has(note.path) || chain.size >= 5 || remaining.count-- <= 0) {
      content.textContent = 'Nested preview stopped here. Open the note to continue.';
      continue;
    }
    pending.push(api('/api/note?path=' + encodeURIComponent(note.path)).then(result => {
      if (!node.isConnected) return;
      if (result.content.length > 200000) { content.textContent = 'Open this note to read the full document'; return; }
      const fragment = locateNoteFragment(result.content, anchor);
      if (fragment === null) { content.textContent = 'Referenced heading or block was not found'; return; }
      content.innerHTML = MD.render(fragment, {
        resolve: value => Boolean(resolveNoteReference(value, note.path).note), embeds: true,
      });
      content.addEventListener('click', event => {
        const link = event.target.closest('a.wl[data-t]');
        if (!link) return;
        event.preventDefault();
        event.stopPropagation();
        const target = resolveNoteReference(link.dataset.t, note.path);
        if (target.note) jumpToNoteAnchor(target.note.path, target.anchor);
        else toast('Referenced note was not found');
      });
      return Promise.all([hydrateNoteDiagrams(content),
        hydrateNoteEmbeds(content, note.path, new Set([...chain, note.path]), remaining)]);
    }).catch(error => {
      content.textContent = error.message;
    }));
  }
  return Promise.all(pending);
}


function followNoteFootnote(link, host) {
  const target = [...host.querySelectorAll('[data-footnote-definition]')]
    .find(item => item.dataset.footnoteDefinition === link.dataset.footnote);
  if (target) target.scrollIntoView({ block: 'center' });
  else toast('Footnote definition not found');
}

function enablePreviewFootnotes(host) {
  host.addEventListener('click', event => {
    const link = event.target.closest('.footnote-ref');
    if (!link) return;
    event.preventDefault();
    followNoteFootnote(link, host);
  });
}

async function chooseNoteReference(path){
  try{
    await flush();
    const {content}=await api('/api/note?path='+encodeURIComponent(path));
    if(cur?.path!==path)return;
    const dialog=overlay('copy-reference',`<h2>Copy reference</h2>
      <label>Section <select></select></label>
      <label>Format <select><option value="wiki">Wikilink</option><option value="embed">Transclusion</option>
      <option value="markdown">Markdown link</option></select></label>
      <input aria-label="Reference" readonly><output role="status"></output>
      <button class="btn sm" data-copy>Copy</button><button class="btn sm" data-close>Close</button>`,'canvas-detail');
    const [anchors,format]=dialog.querySelectorAll('select'),field=dialog.querySelector('input');
    anchors.add(new Option('Whole note',''));
    const seen=new Set();
    for(const line of markdownProse(content)){
      const heading=line.match(/^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$/)?.[1];
      const block=line.match(/(?:^|\s)(\^[\w-]+)\s*$/)?.[1];
      for(const ref of [heading,block])if(ref&&!seen.has(ref)){
        anchors.add(new Option(ref,ref));seen.add(ref);
      }
    }
    const update=()=>{
      const target='/'+path.replace(/\.md$/i,''),ref=anchors.value;
      const unsafe=/[\[\]|#]/.test(target)||/[\[\]|]/.test(ref);
      if(unsafe)format.value='markdown';
      field.value=format.value==='markdown'
        ?'[Note](/'+path.split('/').map(part=>encodeURIComponent(part).replaceAll('(','%28').replaceAll(')','%29')).join('/')+(ref?'#'+encodeURIComponent(ref).replaceAll('(','%28').replaceAll(')','%29'):'')+')'
        :(format.value==='embed'?'!':'')+'[['+target+(ref?'#'+ref:'')+']]';
      dialog.querySelector('output').textContent=unsafe?'Special characters require Markdown format.':'';
    };
    anchors.onchange=format.onchange=update;update();
    dialog.querySelector('[data-close]').onclick=dialog.close;
    dialog.querySelector('[data-copy]').onclick=async()=>{
      try{await navigator.clipboard.writeText(field.value);dialog.close();}
      catch{field.select();dialog.querySelector('output').textContent='Copy the selected text using the keyboard.';}
    };
  }catch(error){toast(error.message);}
}

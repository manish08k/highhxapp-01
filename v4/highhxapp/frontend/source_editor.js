/* Edit the stored Markdown directly, with the same renderer used by note blocks. */
async function openMarkdownSource() {
  if (!cur || view !== 'note' || $('#markdown-source') || openMarkdownSource.loading) return;
  const current = cur;
  openMarkdownSource.loading = true;
  try {
    await flush();
    if (cur !== current || dirty || cur.hold) return;
    const path = cur.path;
    const original = await api('/api/note?raw=1&path=' + encodeURIComponent(path));
    if (cur !== current) return;
    const dialog = overlay('markdown-source', `
      <header class="knowledge-head"><h2 id="markdown-source-title">Markdown source</h2>
        <button class="btn sm" data-close>Close</button></header>
      <div class="source-panes">
        <label>Source<textarea spellcheck="false"></textarea></label>
        <section aria-label="Markdown preview" class="source-preview md"></section>
      </div>
      <footer><p aria-live="polite" data-status></p><button class="btn pri" data-save>Save Markdown</button></footer>`, 'source-dialog');
    const frame = dialog.querySelector('.dlg');
    frame.setAttribute('role', 'dialog');
    frame.setAttribute('aria-modal', 'true');
    frame.setAttribute('aria-labelledby', 'markdown-source-title');
    const source = dialog.querySelector('textarea');
    const preview = dialog.querySelector('.source-preview');
    enablePreviewFootnotes(preview);
    const saveButton = dialog.querySelector('[data-save]');
    const status = dialog.querySelector('[data-status]');
    const trigger = document.activeElement;
    let savingSource = false, timer;
    source.value = original.content;
    source.readOnly = D.role === 'view';
    saveButton.hidden = source.readOnly;
    const tools=highhElement('div',{className:'project-toolbar'}),stats=highhElement('small');
    const theme=highhElement('select',{attrs:{'aria-label':'Document theme'}}),paper=highhElement('select',{attrs:{'aria-label':'Print layout'}});
    const localKey='source-style-'+path;
    for(const t of ['System','Book','Journal','Mono'])theme.add(new Option(t,t));
    for(const t of ['A4','Letter','A5'])paper.add(new Option(t,t));
    const css=highhElement('textarea',{attrs:{rows:3,'aria-label':'Document CSS',placeholder:'h1 { color: teal; } p { line-height: 1.6; }'}});
    const style=highhElement('style'),settings=store.get(localKey,{});
    theme.value=settings.theme||'System';paper.value=settings.paper||'A4';css.value=settings.css||'';
    const typewriter=highhElement('input',{attrs:{type:'checkbox'}});
    typewriter.checked=store.get('source-center',false);
    const center=()=>{
      if(!typewriter.checked)return;
      const mirror=highhElement('div',{text:source.value.slice(0,source.selectionStart)+'\u200b'});
      const computed=getComputedStyle(source);
      Object.assign(mirror.style,{position:'fixed',visibility:'hidden',font:computed.font,lineHeight:computed.lineHeight,
        whiteSpace:'pre-wrap',overflowWrap:'break-word',width:(source.clientWidth-parseFloat(computed.paddingLeft)-parseFloat(computed.paddingRight))+'px'});
      frame.append(mirror);source.scrollTop=mirror.offsetHeight-source.clientHeight/2;mirror.remove();
    };
    typewriter.onchange=()=>{store.set('source-center',typewriter.checked);center();};
    for(const event of ['input','keyup','click'])source.addEventListener(event,center);
    function rules(){
      const base=({Book:'font:18px/1.65 Georgia,serif',Journal:'font:17px/1.7 system-ui',Mono:'font:15px/1.65 monospace'})[theme.value]||'';
      const result=['article{'+base+'}'];
      const sheet=new CSSStyleSheet();sheet.replaceSync(css.value);
      for(const rule of sheet.cssRules){
        if(!/^(article|h[1-6]|p|a|pre|code|blockquote|table|th|td|li|ul|ol|strong|em)$/.test(rule.selectorText))throw Error('Use one document element selector per CSS rule.');
        for(const prop of rule.style){
          if(!/^(color|background-color|font-family|font-weight|font-style|font-size|line-height|letter-spacing|text-align|text-indent|margin(-bottom|-top)?|padding|border(-bottom)?|text-decoration)$/.test(prop)||/[<>\\]|url\s*\(/i.test(rule.style.getPropertyValue(prop)))throw Error('Unsupported document CSS property or value: '+prop);
        }
        result.push(rule.selectorText+'{'+rule.style.cssText+'}');
      }
      return result;
    }
    function update(){
      try{
        style.textContent=rules().map(rule=>'#markdown-source .source-preview'+(rule.startsWith('article{')?rule.slice(7):' '+rule)).join('\n')+'@page{size:'+paper.value+';margin:18mm}';
        store.set(localKey,{css:css.value,theme:theme.value,paper:paper.value});status.textContent='';
      }catch(e){status.textContent=e.message;}
    }
    theme.onchange=paper.onchange=css.onchange=update;
    const insert=text=>{
      if(source.readOnly)return;
      source.setRangeText('\n'+text+'\n',source.selectionStart,source.selectionEnd,'end');
      source.dispatchEvent(new Event('input'));source.focus();
    };
    const formats=highhElement('select',{attrs:{'aria-label':'Insert Markdown'}});
    const examples={Table:'| Topic | Value |\n| --- | ---: |\n| Total | 0 |',Code:'```js\nconst result = 42;\n```',Equation:'$$\n\\frac{x^2}{2}\n$$',Mermaid:'```mermaid\nflowchart LR\nA[Start] --> B[Finish]\n```'};
    Object.assign(examples,{Checklist:'- [ ] ',Quote:'> ',Callout:'> [!NOTE]\n> ',Footnote:'[^1]\n\n[^1]: ',Heading:'## ',Divider:'---'});
    for(const name in examples)formats.add(new Option(name,name));
    const exportDoc=async kind=>{
      try{
        clearTimeout(timer);
        const draft=source.value;
        await render();
        if(!dialog.isConnected||draft!==source.value)throw Error('Draft changed during rendering. Export again.');
        update();
        if(kind==='docx'){
          const result=await api('/api/markdown_docx',{path,text:source.value});
          workspaceDownload(Uint8Array.from(atob(result.bytes),c=>c.charCodeAt(0)),'document.docx','application/vnd.openxmlformats-officedocument.wordprocessingml.document');
          status.textContent=result.warnings.join(' · ');return;
        }
        if(kind==='print'){if(nat)post({type:'printMarkdown'});else window.print();return;}
        const doc=preview.cloneNode(true);
        doc.querySelectorAll('button,iframe,script').forEach(node=>node.remove());
        let embeddedBytes=0;
        for(const img of doc.querySelectorAll('img')){
          const src=img.getAttribute('src')||'';
          if(src.startsWith('data:image/'))continue;
          if(!/^\/(asset|api)\//.test(src)||new URL(img.src).origin!==location.origin){
            img.replaceWith(document.createTextNode(img.alt||'External image omitted'));continue;
          }
          const response=await fetch(img.src,{redirect:'error'});
          if(!response.ok)throw Error('Cannot read an embedded image. Restore the attachment and retry.');
          const blob=await response.blob();
          if(!/^image\/(png|jpeg|webp|gif|avif|bmp)$/i.test(blob.type)){
            img.replaceWith(document.createTextNode(img.alt||'Unsupported image format'));continue;
          }
          embeddedBytes+=blob.size;
          if(embeddedBytes>64*1024*1024)throw Error('Images exceed 64 MiB. Use the vault archive export.');
          img.src=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result);r.onerror=reject;r.readAsDataURL(blob);});
        }
        const html='<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'"><title>Document</title><style>article{margin:auto;max-width:48rem}img,svg{max-width:100%}table{border-collapse:collapse}td,th{padding:.4em;border:1px solid}.tk{color:#7263ac}.ts{color:#21824d}'+rules().join('')+'</style><article>'+doc.innerHTML+'</article>';
        if(!dialog.isConnected||draft!==source.value)throw Error('Draft changed during export.');
        workspaceDownload(html,path.split('/').pop().replace(/\.md$/i,'')+'.html','text/html');
      }catch(e){status.textContent=e.message;}
    };
    tools.append(highhElement('label',{text:'Typewriter ',children:[typewriter]}),theme,paper,
      ...(source.readOnly?[]:[formats,highhButton('Insert',()=>insert(examples[formats.value]))]),
      highhButton('Print / PDF',()=>exportDoc('print')),highhButton('HTML',()=>exportDoc('html')),highhButton('DOCX',()=>exportDoc('docx')));
    frame.querySelector('.source-panes').before(tools,highhElement('details',{children:[highhElement('summary',{text:'Custom document CSS · element typography, colors and spacing'}),css]}),stats,style);
    if(!source.readOnly){
      tools.append(highhButton('Rich text',()=>formatNoteSelection(source)),highhButton('Multi-cursor editor',()=>advancedMarkdown(source)));
      source.addEventListener('keydown',event=>{
        if(!(event.ctrlKey||event.metaKey)||event.altKey)return;
        const key=event.key.toLowerCase();
        if(!['s','b','i','e'].includes(key))return;
        event.stopPropagation();event.preventDefault();
        if(key==='s'){saveButton.click();return;}
        const token=key==='b'?'**':key==='i'?'*':String.fromCharCode(96);
        const start=source.selectionStart,end=source.selectionEnd;
        source.setRangeText(token+source.value.slice(start,end)+token,start,end);
        source.setSelectionRange(start+token.length,end+token.length);source.dispatchEvent(new Event('input'));
      });
    }
    if(D.role==='owner')tools.append(highhButton('Publish saved note',()=>{
      if(original.content!==source.value){status.textContent='Save your edits first.';return;}
      notePublications(path);
    }));
    sourceTools(frame,source,preview,tools,status,path);
    const side=sideNoteEditor(frame,tools,status,path,source.readOnly);
    update();
    const previewContext=()=>({resolve:wikiResolve,embeds:true,editChecks:!source.readOnly});
    preview.addEventListener('change',event=>{
      const input=event.target.closest('input[data-task-line]');
      if(!input||input.disabled||source.readOnly)return;
      const line=Number(input.dataset.taskLine),lines=source.value.split('\n');
      if(preview.snapshot!==source.value||!/^\s*[-*+]\s+\[[ xX]\]/.test(lines[line])){
        status.textContent='Source changed. Toggle the task in the refreshed preview.';
        render();return;
      }
      lines[line]=lines[line].replace(/\[[ xX]\]/,input.checked?'[x]':'[ ]');
      const start=source.selectionStart,end=source.selectionEnd;
      source.value=lines.join('\n');source.setSelectionRange(start,end);
      source.dispatchEvent(new Event('input'));
    });
    if(!source.readOnly){
      const attach=highhElement('input',{attrs:{type:'file',multiple:'','aria-label':'Insert local attachments'}});
      attach.hidden=true;tools.append(attach,highhButton('Attach files',()=>attach.click()));
      attach.onchange=async()=>{
        const files=Array.from(attach.files);attach.value='';
        if(!files.length)return;
        attach.disabled=true;saveButton.disabled=true;
        try{
          for(const file of files){
            if(!dialog.isConnected)return;
            const asset=await upload(file,p=>status.textContent='Uploading '+file.name+' · '+Math.round(p*100)+'%');
            const relative='../'.repeat(path.split('/').length-1)+'_assets/'+asset.name;
            const label=asset.display.replace(/[\[\]\r\n]/g,' ');
            if(!dialog.isConnected)return;
            insert((asset.kind==='image'?'!':'')+'['+label+']('+relative+')');
          }
          status.textContent='Attachments saved in _assets. Save Markdown to retain the links.';
        }catch(error){status.textContent=error.message;}
        finally{attach.disabled=false;saveButton.disabled=false;}
      };
    }
    const render = () => {
      const words=source.value.match(/[\p{L}\p{N}]+/gu)?.length||0;
      stats.textContent=words+' words · '+source.value.length+' characters · '+source.value.split('\n').length+' lines · '+Math.ceil(words/220)+' min read';
      preview.snapshot=source.value;
      const visible=source.value.replace(/^---[ \t]*\r?\n[\s\S]*?\n---[ \t]*(?:\r?\n|$)/,header=>'\n'.repeat(header.split('\n').length-1));
      preview.innerHTML=MD.render(visible,previewContext());
      return Promise.all([hydrateNoteDiagrams(preview),hydrateNoteEmbeds(preview,path)]);
    };
    const close = dialog.close;
    dialog.close = async () => {
      if (savingSource||side.busy()) return;
      if ((side.dirty()||source.value !== original.content) &&
          !(await confirmBox('Discard unsaved changes in both panes?', 'Discard', true))) return;
      clearTimeout(timer);
      close();
      trigger?.focus();
    };
    dialog.querySelector('[data-close]').onclick = dialog.close;
    source.oninput = () => { clearTimeout(timer); timer = setTimeout(render, 100); };
    saveButton.onclick = async () => {
      if (savingSource||side.busy())return;
      if(side.dirty()){status.textContent='Save the second note or discard its changes before closing.';return;}
      if (source.value === original.content) return dialog.close();
      savingSource = true;
      saveButton.disabled = true;
      source.readOnly = true;
      status.textContent = 'Saving…';
      try {
        const result = await api('/api/save', { path, content: source.value, base: original.mtime, raw: true });
        if (result.conflict) {
          status.textContent = 'This note changed on disk. Copy this draft before closing and reopening the note.';
          return;
        }
        clearTimeout(timer);
        close();
        trigger?.focus();
        if (cur === current) {
          cur = null;
          await openNote(result.path);
        }
        await loadTree();
      } catch (error) {
        if (dialog.isConnected) status.textContent = error.message;
        else toast(error.message);
      } finally {
        savingSource = false;
        saveButton.disabled = false;
        source.readOnly = false;
      }
    };
    render();
    source.focus();
  } catch (error) {
    toast(error.message);
  } finally {
    openMarkdownSource.loading = false;
  }
}

$('#bSource').onclick = openMarkdownSource;
function sourceTools(frame,source,preview,tools,status,path){
  const input=(name,max=250)=>highhElement('input',{attrs:{placeholder:name,'aria-label':name,maxlength:max}});
  const panes=frame.querySelector('.source-panes');
  const panel=title=>{
    const box=highhElement('details'),inner=highhElement('div',{className:'project-toolbar'});
    box.append(highhElement('summary',{text:title}),inner);panes.before(box);return inner;
  };
  const spelling=highhElement('input',{attrs:{type:'checkbox'}});
  spelling.checked=source.spellcheck=store.get('source-spell',false)===true;
  spelling.onchange=()=>{source.spellcheck=spelling.checked;store.set('source-spell',spelling.checked);};
  const mode=highhElement('select',{attrs:{'aria-label':'Markdown layout'}});
  for(const [key,name] of [['split','Split panes'],['write','Writing focus'],['read','Reading mode']])mode.add(new Option(name,key));
  mode.onchange=()=>{
    panes.style.gridTemplateColumns=mode.value==='split'?'':'minmax(0,1fr)';
    source.parentElement.style.display=mode.value==='read'?'none':'';
    preview.style.display=mode.value==='write'?'none':'';
    if(panes.adjustColumns)panes.adjustColumns();
    if(mode.value==='read'){preview.tabIndex=0;preview.focus();}else source.focus();
  };
  tools.append(mode,highhElement('label',{text:'Spell check ',children:[spelling]}),
    highhButton('Markdown',()=>workspaceDownload(source.value,path.split('/').pop(),'text/markdown;charset=utf-8')));
  const find=panel('Find and replace'),needle=input('Find text',1000),replacement=input('Replace with',1000);
  const exact=highhElement('input',{attrs:{type:'checkbox'}});
  const pattern=()=>new RegExp(needle.value.replace(/[.*+?^$\x7b\x7d()|[\]\\]/g,'\\$&'),exact.checked?'gu':'giu');
  const locate=()=>{
    if(!needle.value)return;
    const re=pattern();re.lastIndex=source.selectionEnd;
    const match=re.exec(source.value)||re.exec(source.value);
    if(!match){status.textContent='No match.';return;}
    if(mode.value==='read'){mode.value='split';mode.onchange();}
    source.focus();source.setSelectionRange(match.index,match.index+match[0].length);
    status.textContent='Match at character '+(match.index+1);
  };
  const change=(text,start,end)=>{
    if(source.readOnly)return;
    if(source.value.length+text.length-(end-start)>2000000){status.textContent='Edit exceeds the source size limit.';return;}
    source.setRangeText(text,start,end,'end');source.dispatchEvent(new Event('input'));
  };
  needle.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();locate();}};
  find.append(needle,highhElement('label',{text:'Match case ',children:[exact]}),highhButton('Find next',locate));
  if(!source.readOnly)find.append(replacement,highhButton('Replace selection',()=>{
    const {selectionStart:a,selectionEnd:b}=source,m=pattern().exec(source.value.slice(a,b));
    if(!needle.value||!m||m[0].length!==b-a){locate();return;}
    change(replacement.value,a,b);locate();
  }),highhButton('Replace all',()=>{
    if(!needle.value)return;
    const n=Array.from(source.value.matchAll(pattern()),()=>1).length;
    if(!n){status.textContent='No match.';return;}
    if(source.value.length+n*(replacement.value.length-needle.value.length)>2000000){status.textContent='Result too large.';return;}
    if(confirm('Replace '+n+' matches, including any frontmatter and code?')){
      change(source.value.replace(pattern(),()=>replacement.value),0,source.value.length);
      status.textContent=n+' replacements';
    }
  }));
  source.addEventListener('keydown',e=>{
    if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='f'){
      e.preventDefault();e.stopPropagation();find.parentElement.open=true;
      if(source.selectionEnd>source.selectionStart)needle.value=source.value.slice(source.selectionStart,source.selectionEnd).slice(0,1000);
      needle.focus();needle.select();
    }
  });
  const cite=panel('Citations and bibliography'),key=input('Citation key',64),title=input('Work title'),author=input('Author'),year=input('Publication year',4),url=input('Source URL',1500);
  const list=highhElement('section');list.style.width='100%';
  function references(){
    const entries=new Map(),used=new Set(),duplicates=new Set();
    for(const line of markdownProse(source.value)){
      const def=line.match(/^\[@([\w:.-]+)\]:\s*(.+)$/);
      if(def){if(entries.has(def[1]))duplicates.add(def[1]);entries.set(def[1],def[2]);}
      else for(const ref of line.matchAll(/\[@([\w:.-]+)\]/g))used.add(ref[1]);
    }
    return {entries,used,duplicates};
  }
  const insert=id=>{
    if(mode.value==='read'){mode.value='split';mode.onchange();}
    change('[@'+id+']',source.selectionEnd,source.selectionEnd);source.focus();
  };
  const refresh=()=>{
    const {entries,used,duplicates}=references();
    list.replaceChildren();
    for(const id of used)if(!entries.has(id))list.append(highhElement('p',{text:'Missing definition · '+id}));
    for(const [id,value] of entries){
      const row=highhElement('p',{text:id+' · '+value+(duplicates.has(id)?' · Duplicate key':'')+(used.has(id)?'':' · Uncited')+' '});
      if(!source.readOnly)row.append(highhButton('Cite '+id,()=>insert(id)));
      list.append(row);
    }
    if(!entries.size&&!used.size)list.textContent='No citations in this draft.';
  };
  if(!source.readOnly)cite.append(key,title,author,year,url,highhButton('Add reference',()=>{
    try{
      const id=key.value.trim();
      if(!/^[\w:.-]{1,64}$/.test(id)||!title.value.trim()||references().entries.has(id))throw Error('Choose a unique key and a title.');
      if(year.value&&!/^\d{4}$/.test(year.value))throw Error('Enter a four-digit year.');
      let link='';
      if(url.value){
        let parsed;
        try{parsed=new URL(url.value);}catch{throw Error('Enter a valid source URL.');}
        if(!['https:','http:'].includes(parsed.protocol)||parsed.username||parsed.password)throw Error('Choose an HTTP or HTTPS source without credentials.');
        link='[Source]('+parsed.href.replaceAll(')','%29').replaceAll('(','%28')+')';
      }
      const text=[author.value.trim(),year.value?'('+year.value+')':'',title.value.trim(),link].filter(Boolean).join(' ');
      const a=source.selectionStart,b=source.selectionEnd;
      change('\n\n[@'+id+']: '+text+'\n',source.value.length,source.value.length);
      source.setSelectionRange(a,b);refresh();
    }catch(e){status.textContent=e.message;}
  }));
  cite.append(highhButton('Export bibliography',()=>{
    const {entries,duplicates}=references();
    if(!entries.size||duplicates.size){status.textContent='Add references and resolve duplicate keys first.';return;}
    workspaceDownload('# References\n\n'+Array.from(entries,([id,value])=>'- **'+id+'** '+value).join('\n')+'\n','references.md','text/markdown');
  }),list);
  cite.parentElement.ontoggle=refresh;
  source.addEventListener('input',()=>{if(cite.parentElement.open)refresh();});
}

function advancedMarkdown(source){
  if(source.readOnly||document.querySelector('#advanced-markdown'))return;
  const initial=source.value;
  const dialog=overlay('advanced-markdown',`
    <header class="knowledge-head"><h2>Markdown editor</h2>
      <button class="btn" data-close>Cancel</button><button class="btn pri" data-apply>Apply to draft</button></header>
    <div class="project-toolbar" data-controls></div>
    <p>Alt or Option click adds cursors. Shift with Alt or Option drag selects a rectangle. Ctrl or Command F searches. Apply changes to return to the source draft.</p>
    <div class="source-panes"><div class="note-code"></div><section aria-label="Live Markdown preview" class="source-preview md"></section></div>
    <output role="status"></output>`,'source-dialog');
  const get=q=>dialog.querySelector(q),preview=get('.source-preview'),feedback=get('output');
  let timer,editor;
  const render=()=>{
    if(!dialog.isConnected)return;
    const text=editor.view.state.doc.toString();
    preview.innerHTML=MD.render(text.replace(/^---[ \t]*\r?\n[\s\S]*?\n---[ \t]*(?:\r?\n|$)/,''),{resolve:wikiResolve});
    hydrateNoteDiagrams(preview).catch(error=>feedback.textContent=error.message);
  };
  const update=(state,changed)=>{
    feedback.textContent=state.selection.ranges.length+' selections · '+state.doc.lines+' lines';
    if(changed){clearTimeout(timer);timer=setTimeout(render,160);}
  };
  const close=dialog.close;
  const finish=()=>{clearTimeout(timer);editor?.view.destroy();close();};
  const apply=()=>{
    const text=editor.view.state.doc.toString(),range=editor.view.state.selection.main;
    if(source.value!==initial||!source.isConnected){feedback.textContent='Source changed. Copy your edits before closing.';return;}
    finish();
    source.value=text;source.setSelectionRange(range.from,range.to);source.dispatchEvent(new Event('input'));source.focus();
  };
  try{editor=CM.noteEditor(get('.note-code'),initial,update,apply,source.spellcheck);}
  catch(error){finish();throw error;}
  const view=editor.view;
  const toolbar=get('[data-controls]');
  for(const [label,run] of [['Undo',editor.undo],['Redo',editor.redo],['Fold all',editor.fold],['Unfold all',editor.unfold],['Search',()=>CM.openSearchPanel(view)]]){
    toolbar.append(highhButton(label,()=>{view.focus();run();}));
  }
  toolbar.append(highhButton('Select all occurrences',()=>{
    const {doc,selection}=view.state,needle=doc.sliceString(selection.main.from,selection.main.to);
    if(!needle){feedback.textContent='Select some text to match.';return;}
    const text=doc.toString(),ranges=[];
    for(let pos=0;(pos=text.indexOf(needle,pos))!==-1;pos+=needle.length){
      if(ranges.length>=2000){feedback.textContent='Select a more specific phrase. Limit 2,000 matches.';return;}
      ranges.push(selection.constructor.range(pos,pos+needle.length));
    }
    view.dispatch({selection:selection.constructor.create(ranges)});view.focus();
  }));
  get('[data-apply]').onclick=apply;
  dialog.close=async()=>{
    if(view.state.doc.toString()!==initial&&!await confirmBox('Discard the advanced editor changes?','Discard',true))return;
    finish();
  };
  get('[data-close]').onclick=dialog.close;
  view.dispatch({selection:{anchor:source.selectionStart,head:source.selectionEnd},scrollIntoView:true});
  render();view.focus();
}

function sideNoteEditor(frame,tools,status,path,readOnly){
  const panes=frame.querySelector('.source-panes'),preview=panes.querySelector('.source-preview');
  const mode=tools.querySelector('[aria-label="Markdown layout"]');
  const side=projectNode('section'),bar=projectNode('div',null,'project-toolbar');
  const field=projectNode('textarea'),picker=projectNode('select'),width=projectNode('input');
  picker.setAttribute('aria-label','Second note');field.setAttribute('aria-label','Second Markdown source');
  field.readOnly=readOnly;field.spellcheck=true;side.hidden=true;
  side.append(bar,field);panes.append(side);
  const list=()=>{
    picker.replaceChildren(new Option('Second note…',''));
    for(const note of allNotes())if(note.path!==path)picker.add(new Option(note.path,note.path));
  };
  list();
  width.type='range';width.min=25;width.max=75;width.value=store.get('markdown-width',50);
  width.setAttribute('aria-label','Left pane width in percent');
  let active='',original='',base=0,busy=false;
  const dirty=()=>!!active&&field.value!==original;
  const layout=panes.adjustColumns=()=>{
    const dual=active||mode.value==='split';
    panes.style.gridTemplateColumns=dual&&panes.clientWidth>630?'minmax(0,'+width.value+'fr) minmax(0,'+(100-width.value)+'fr)':'minmax(0,1fr)';
    width.hidden=!dual;
    side.hidden=!active;
    preview.style.display=active||mode.value==='write'?'none':'';
    mode.disabled=!!active;
  };
  const resize=new ResizeObserver(layout);
  resize.observe(panes);
  const cleanup=new MutationObserver(()=>{
    if(!frame.isConnected){resize.disconnect();cleanup.disconnect();}
  });
  cleanup.observe(document.body,{childList:true,subtree:true});
  width.oninput=()=>{layout();store.set('markdown-width',Number(width.value));};
  const lock=value=>{
    busy=value;field.readOnly=readOnly||value;picker.disabled=value;
    for(const button of bar.querySelectorAll('button'))button.disabled=value;
  };
  const load=async target=>{
    if(busy)return;
    if(dirty()&&!await confirmBox('Discard the second note draft?','Discard',true)){picker.value=active;return;}
    lock(true);
    try{
      const item=target?await api('/api/note?raw=1&path='+encodeURIComponent(target)):null;
      active=target;picker.value=target;field.value=original=item?.content||'';base=item?.mtime||0;
      if(active){mode.value='split';mode.onchange();}else layout();
      status.textContent=active?'Editing '+active:'Preview restored.';
    }catch(error){picker.value=active;status.textContent=error.message;}
    finally{lock(false);}
  };
  picker.onchange=()=>load(picker.value);
  if(!readOnly)bar.append(projectButton('Save second note',async()=>{
    if(!dirty()||busy)return;
    lock(true);
    try{
      const result=await api('/api/save',{path:active,base,content:field.value,raw:true});
      if(result.conflict)throw Error('Second note changed on disk. Download your draft before reloading.');
      original=field.value;active=result.path;base=result.mtime;
      await loadTree();list();picker.value=active;
      status.textContent='Saved '+active;
    }catch(error){status.textContent=error.message;}
    finally{lock(false);}
  }));
  bar.append(projectButton('Reload',()=>load(active)),projectButton('Download draft',()=>workspaceDownload(field.value,active.split('/').pop(),'text/markdown;charset=utf-8')),
    projectButton('Close second note',()=>load('')));
  tools.append(picker,width);layout();
  return {dirty,busy:()=>busy};
}

function textDocuments(folder){
  const dialog=overlay('text-documents',`
    <h2>Plain text files</h2><p data-folder></p>
    <div class="project-toolbar"><select aria-label="Open text file"></select>
    <button class="btn" data-refresh>Refresh files</button>
    <label>Filename <input maxlength="218" placeholder="Notes.txt"></label>
    <button class="btn" data-save>Save</button>
    <button class="btn" data-download>Download</button>
    <button class="btn" data-close>Close</button></div>
    <textarea aria-label="Plain text" spellcheck="true" style="width:100%;height:52vh;resize:vertical;font:inherit;color:inherit;background:transparent"></textarea>
    <output role="status"></output>`,'source-dialog');
  const get=q=>dialog.querySelector(q),picker=get('select'),editor=get('textarea'),name=get('input'),status=get('output');
  get('[data-folder]').textContent=folder+' · UTF-8 · up to 2 MB · change the filename to save a copy';
  const request=(op,fields={})=>api('/api/text_document',{folder,op,...fields});
  let file='',saved='',base=null,busy=false;
  const discard=()=>editor.value===saved||confirm('Discard unsaved text?');
  const close=dialog.close;
  dialog.close=()=>{if(!busy&&discard())close();};
  get('[data-close]').onclick=()=>dialog.close();
  const run=async fn=>{
    if(busy)return;
    busy=true;
    editor.readOnly=name.readOnly=picker.disabled=true;
    status.textContent='Working…';
    try{status.textContent=await fn();}
    catch(error){status.textContent=error.message;}
    finally{busy=false;editor.readOnly=name.readOnly=picker.disabled=false;picker.value=file;}
  };
  const list=async()=>{
    const {files}=await request('list');
    picker.replaceChildren(new Option('New text file',''));
    for(const item of files)picker.add(new Option(item,item));
    if(file&&!files.includes(file))picker.add(new Option(file+' (missing)',file));
    return files.length+' files';
  };
  picker.onchange=()=>{
    const next=picker.value;
    if(!discard()){picker.value=file;return;}
    run(async()=>{
      const doc=next?await request('read',{name:next}):{content:'',base:null};
      file=name.value=next;editor.value=doc.content;saved=editor.value;base=doc.base;
      return next?'Opened '+next:'New document';
    });
  };
  get('[data-refresh]').onclick=()=>run(list);
  get('[data-save]').onclick=()=>run(async()=>{
    let target=name.value.trim();
    if(!target)throw Error('Enter a filename.');
    if(!/\.txt$/i.test(target))target+='.txt';
    const result=await request('save',{name:target,content:editor.value,base:target===file?base:null});
    file=name.value=target;saved=editor.value;base=result.base;
    if(!Array.from(picker.options).some(o=>o.value===file))picker.add(new Option(file,file));
    return 'Saved '+file;
  });
  get('[data-download]').onclick=()=>workspaceDownload(editor.value,(name.value.trim()||'Document').replace(/\.txt$/i,'')+'.txt','text/plain;charset=utf-8');
  dialog.addEventListener('keydown',e=>{
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'){
      e.preventDefault();e.stopPropagation();get('[data-save]').click();
    }
  });
  run(list);
}

async function notePublications(path){
  if($('#note-publications'))return;
  const dialog=overlay('note-publications',`
    <h2>Publish a snapshot</h2>
    <p data-origin></p>
    <p>Only the saved note is published. Attachments and linked pages are excluded. Check visible labels, URLs and text before sharing. Later edits do not change this snapshot.</p>
    <iframe title="Snapshot preview" sandbox="" style="width:100%;height:30vh;background:white" referrerpolicy="no-referrer"></iframe>
    <div class="project-toolbar">
    <label>Access <select><option value="private">Anyone with the secret link</option><option value="public">Public URL</option></select></label>
    <label>Days <input type="number" value="7" min="1" max="365"></label>
    <button class="btn" data-preview>Refresh preview</button>
    <button class="btn pri" data-publish disabled>Publish</button>
    <button class="btn" data-close>Close</button></div>
    <output role="status"></output>
    <input type="text" aria-label="Share URL" readonly hidden autocomplete="off" style="width:100%">
    <h3>Active publications across this workspace</h3><section></section>`,'project-editor');
  const get=q=>dialog.querySelector(q),list=get('section'),status=get('output'),link=get('[readonly]'),publish=get('[data-publish]');
  const request=(op,data={})=>api('/api/publications',{op,...data});
  let origin='',version='',busy=false;
  const close=dialog.close;
  dialog.close=()=>{if(!busy){link.value='';close();}};
  get('[data-close]').onclick=()=>dialog.close();
  const run=async fn=>{
    if(busy)return;
    busy=true;publish.disabled=true;
    try{await fn();}
    catch(error){status.textContent=error.message;}
    finally{busy=false;publish.disabled=!version||!origin;}
  };
  const show=url=>{link.value=url;link.hidden=false;link.focus();link.select();};
  async function refresh(){
    const result=await request('list');
    origin=result.origin;
    get('[data-origin]').textContent=origin||'Configure HIGHHX_COLLAB_URL, HIGHHX_COLLAB_BIND, HIGHHX_COLLAB_CERT and HIGHHX_COLLAB_KEY to enable HTTPS publishing.';
    list.replaceChildren();
    if(!result.items.length)list.textContent='No active publications.';
    for(const item of result.items){
      const row=document.createElement('p');
      row.textContent=item.title+' · '+(item.private?'Secret link':'Public')+' · expires '+new Date(item.expires*1000).toLocaleString()+' ';
      if(!item.private&&origin)row.append(highhButton('Show URL',()=>show(origin+'/read/'+item.slug)));
      row.append(highhButton('Unpublish',()=>run(async()=>{
        if(!confirm('Remove this snapshot? Existing downloads will remain.'))return;
        await request('remove',{slug:item.slug});
        link.hidden=true;link.value='';status.textContent='Publication removed.';await refresh();
      })));
      list.append(row);
    }
  }
  const preview=()=>run(async()=>{
    status.textContent='Loading saved snapshot…';version='';
    await refresh();
    if(!path){status.textContent='Open a saved note to publish it.';return;}
    const result=await request('preview',{path});
    get('iframe').srcdoc=result.html;version=result.version;
    status.textContent='Check the preview before publishing.';
  });
  get('[data-preview]').onclick=preview;
  publish.onclick=()=>run(async()=>{
    const privateLink=get('select').value==='private',days=get('[type=number]').valueAsNumber;
    if(!confirm('Publish this '+(privateLink?'secret-link':'public')+' snapshot on '+origin+' for '+days+' days?'))return;
    const result=await request('publish',{origin,path,version,private:privateLink,days});
    show(result.url);status.textContent=privateLink?'Copy the selected secret link now. It cannot be recovered later.':'Public URL ready.';
    await refresh();
  });
  await preview();
}

function formatNoteSelection(source){
  const from=source.selectionStart,to=source.selectionEnd,initial=source.value;
  const selection=initial.slice(from,to);
  const dialog=overlay('rich-note-selection',`
    <h2>Rich text</h2><p>Edit the selection or insert formatted text at the cursor. Review the Markdown before applying changes.</p>
    <div class="project-toolbar"></div>
    <div class="md" role="textbox" aria-label="Rich text editor" aria-multiline="true" contenteditable="true" spellcheck="true"
      style="white-space:pre-wrap;min-height:12rem;max-height:42vh;overflow:auto;border:1px solid currentColor;padding:1rem"></div>
    <details><summary>Markdown to insert</summary><pre style="white-space:pre-wrap"></pre></details>
    <output role="status"></output><div class="btns"><button class="btn" data-cancel>Cancel</button>
    <button class="btn pri" data-apply>Apply to source</button></div>`,'source-dialog');
  const get=q=>dialog.querySelector(q),body=get('[contenteditable]'),tools=get('.project-toolbar'),status=get('output');
  const serialize=node=>{
    if(node.nodeType===Node.TEXT_NODE)return node.data.replaceAll('\u00a0',' ');
    if(node.nodeType!==Node.ELEMENT_NODE)return '';
    const tag=node.localName;
    if(tag==='br')return '\n';
    const children=Array.from(node.childNodes,serialize).join('');
    const marker=({b:'**',strong:'**',i:'*',em:'*',strike:'~~',del:'~~',s:'~~',code:'`'})[tag];
    if(marker)return children.replace(/^(\s*)(\S(?:[\s\S]*\S)?)(\s*)$/,(_,left,value,right)=>left+marker+value+marker+right);
    if(tag==='li')return (node.parentNode.localName==='ol'?Array.from(node.parentNode.children).indexOf(node)+1+'. ':'- ')+children.trimEnd()+'\n';
    if(tag==='a'){
      const url=node.getAttribute('href')||'';
      if(!/^https?:\/\/[^\s()]+$/i.test(url))return children;
      return '['+children+']('+url+')';
    }
    if(tag==='blockquote')return children.trimEnd().split('\n').map(line=>'> '+line).join('\n')+'\n';
    if(/^h[1-6]$/.test(tag))return '#'.repeat(Number(tag[1]))+' '+children.trimEnd()+'\n';
    if(node!==body&&['p','div','ol','ul'].includes(tag))return (node.previousSibling&&node.previousSibling.nodeType===3?'\n':'')+children.replace(/\n$/,'')+'\n';
    return children;
  };
  body.textContent=selection;
  const changed=()=>{get('pre').textContent=serialize(body);};
  body.oninput=changed;changed();
  body.onpaste=e=>{
    e.preventDefault();
    document.execCommand('insertText',false,e.clipboardData.getData('text/plain'));changed();
  };
  body.ondrop=e=>e.preventDefault();
  body.onclick=e=>{if(e.target.closest('a'))e.preventDefault();};
  const command=(name,value)=>{
    body.focus();
    if(!document.execCommand(name,false,value))status.textContent='Select text in the editor and retry.';
    else status.textContent='';
    changed();
  };
  for(const [title,name,value] of [['Bold','bold'],['Italic','italic'],['Strike','strikeThrough'],
    ['Heading','formatBlock','h2'],['Paragraph','formatBlock','p'],['Quote','formatBlock','blockquote'],
    ['Bullets','insertUnorderedList'],['Numbered list','insertOrderedList'],['Remove formatting','removeFormat'],
    ['Undo','undo'],['Redo','redo']]){
    const button=highhButton(title,()=>command(name,value));button.onmousedown=e=>e.preventDefault();tools.append(button);
  }
  const link=highhButton('Link',()=>{
    const input=prompt('HTTPS address');if(!input)return;
    try{
      const url=new URL(input);
      if(url.protocol!=='https:'||url.username||url.password||/[()]/.test(url.href))throw Error();
      command('createLink',url.href);
    }catch{status.textContent='Use an HTTPS address without credentials or parentheses.';}
  });
  link.onmousedown=e=>e.preventDefault();tools.append(link);
  const close=dialog.close;
  dialog.close=()=>{if(serialize(body)===selection||confirm('Discard rich text changes?'))close();};
  get('[data-cancel]').onclick=dialog.close;
  get('[data-apply]').onclick=()=>{
    if(!source.isConnected||source.value!==initial){status.textContent='The note changed. Copy your text before closing.';return;}
    const value=serialize(body);
    if(value.length+initial.length-(to-from)>2000000){status.textContent='Result too large.';return;}
    source.setRangeText(value,from,to,'end');source.dispatchEvent(new Event('input'));close();source.focus();
  };
  body.focus();
}

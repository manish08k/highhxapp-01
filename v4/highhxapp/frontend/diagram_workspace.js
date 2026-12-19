async function diagramOutput(mode,source){
  if(mode==='math')return renderEquation(source,true);
  if(mode==='plantuml'){
    const result=await api('/api/diagram_render',{source});
    const doc=new DOMParser().parseFromString(result.svg,'image/svg+xml');
    if(doc.documentElement.localName!=='svg')throw new Error('The renderer returned invalid SVG.');
    return document.importNode(doc.documentElement,true);
  }
  if(mode==='mermaid-full')return renderMermaidIsolated(source);
  try{return renderLocalDiagram(source);}
  catch(error){if(D.role&&D.role!=='owner')throw error;return renderMermaidIsolated(source);}
}
async function diagramDownload(svg,format){
  const input=new Blob([new XMLSerializer().serializeToString(svg)],{type:'image/svg+xml;charset=utf-8'});
  if(format==='svg'){downloadCanvasFile(input,'diagram.svg');return;}
  const image=new Image(),url=URL.createObjectURL(input);
  try{
    image.src=url;await image.decode();
    const canvas=document.createElement('canvas');
    const scale=Math.min(2,4096/Math.max(image.naturalWidth,image.naturalHeight));
    canvas.width=Math.max(1,Math.ceil(image.naturalWidth*scale));
    canvas.height=Math.max(1,Math.ceil(image.naturalHeight*scale));
    canvas.getContext('2d').drawImage(image,0,0,canvas.width,canvas.height);
    const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
    if(!blob)throw new Error('Could not export a PNG at this size.');
    downloadCanvasFile(blob,'diagram.png');
  }finally{URL.revokeObjectURL(url);}
}
function hydrateNoteDiagrams(host){
  const pending=[];
  pending.push(hydrateEquations(host));
  for(const code of [...host.querySelectorAll('pre[data-lang="mermaid"],pre[data-lang="plantuml"]')]){
    const mode=code.dataset.lang,source=code.querySelector('code')?.textContent||'';
    const frame=projectNode('figure',null,'local-diagram');
    const output=projectNode('div'),details=projectNode('details');
    details.append(projectNode('summary','Diagram source'),projectNode('pre',source));
    frame.append(output,details);code.replaceWith(frame);
    pending.push(diagramOutput(mode,source).then(node=>{
      if(!frame.isConnected)return;
      output.replaceChildren(node);
      const save=projectButton('Export SVG',async()=>{try{await diagramDownload(node,'svg');}catch(error){toast(error.message);}});
      frame.append(save);
    }).catch(error=>{output.textContent=error.message;output.className='math-error';details.open=true;}));
  }
  return Promise.all(pending);
}

function openDiagrams(){
  if($('#diagram-workspace')||(D.role&&D.role!=='owner'))return;
  const dialog=overlay('diagram-workspace',`
    <header class="knowledge-head"><h2>Diagrams and equations</h2><button class="btn sm" data-close>Close</button></header>
    <div class="project-toolbar">
      <label>Source type <select aria-label="Source type" data-mode><option value="mermaid">Mermaid · automatic</option><option value="mermaid-full">Mermaid · full renderer</option>
        <option value="plantuml">Local PlantUML</option><option value="math">LaTeX math</option></select></label>
      <button class="btn pri" data-render>Render</button><button class="btn sm" data-svg disabled>Export SVG</button>
      <button class="btn sm" data-png disabled>Export PNG</button><button class="btn sm" data-copy>Copy Markdown</button>
    </div>
    <div class="diagram-panes"><label>Source<textarea spellcheck="false"></textarea></label><div data-output></div></div>
    <p aria-live="polite" data-status></p>`,'diagram-dialog');
  const frame=dialog.querySelector('.dlg');frame.setAttribute('role','dialog');
  frame.setAttribute('aria-label','Diagrams and equations');frame.setAttribute('aria-modal','true');
  const get=name=>dialog.querySelector('[data-'+name+']');
  const input=dialog.querySelector('textarea'),mode=get('mode'),output=get('output'),status=get('status');
  let generation=0,svg=null,timer;
  const drafts=store.get('diagramDrafts',{});
  mode.value=store.get('diagramMode','mermaid');input.value=drafts[mode.value]||'';
  const render=async()=>{
    const id=++generation;svg=null;get('svg').disabled=get('png').disabled=true;
    if(!input.value.trim()){output.replaceChildren();status.textContent='Enter source to preview.';return;}
    status.textContent='Rendering locally…';
    try{
      const node=await diagramOutput(mode.value,input.value);
      if(id!==generation||!dialog.isConnected)return;
      output.replaceChildren(node);
      if(node.localName==='svg'){svg=node;get('svg').disabled=get('png').disabled=false;}
      status.textContent='Rendered';
    }catch(error){if(id===generation){output.replaceChildren();status.textContent=error.message;}}
  };
  input.oninput=()=>{
    drafts[mode.value]=input.value;store.set('diagramDrafts',drafts);
    if(mode.value!=='plantuml'){clearTimeout(timer);timer=setTimeout(render,180);}
  };
  mode.onchange=()=>{
    store.set('diagramMode',mode.value);input.value=drafts[mode.value]||'';render();
  };
  get('render').onclick=render;
  get('close').onclick=dialog.close;
  for(const format of ['svg','png'])get(format).onclick=async()=>{
    if(!svg)return;
    try{await diagramDownload(svg,format);}catch(error){status.textContent=error.message;}
  };
  get('copy').onclick=async()=>{
    if(!input.value.trim())return toast('Enter source before copying.');
    const text=mode.value==='math'?'$$\n'+input.value+'\n$$':'```'+(mode.value==='mermaid-full'?'mermaid':mode.value)+'\n'+input.value+'\n```';
    try{await navigator.clipboard.writeText(text);toast('Markdown copied');}
    catch{promptBox('Copy this Markdown',text,'Done');}
  };
  render();input.focus();
}
$('#fDiagrams').onclick=openDiagrams;

let highhxMermaidBundle;
async function renderMermaidIsolated(source){
  if(!source.trim()||source.length>30000||source.split('\n').length>800)
    throw Error('Use 1–30,000 characters and up to 800 diagram lines.');
  if(/^[ \t]*(?:%%\{|---|click\s)/mi.test(source))
    throw Error('Diagram configuration and click handlers are disabled.');
  if(!highhxMermaidBundle)highhxMermaidBundle=fetch('/renderer/mermaid.js',{redirect:'error'}).then(async response=>{
    if(!response.ok)throw Error('Offline Mermaid bundle unavailable.');
    const bytes=new Uint8Array(await response.arrayBuffer()),parts=[];
    for(let i=0;i<bytes.length;i+=24576)parts.push(btoa(String.fromCharCode(...bytes.subarray(i,i+24576))));
    return parts.join('');
  }).catch(error=>{highhxMermaidBundle=null;throw error;});
  const bundle=await highhxMermaidBundle;
  return new Promise((resolve,reject)=>{
    const frame=document.createElement('iframe');
    frame.setAttribute('sandbox','allow-scripts');
    frame.title='Isolated diagram renderer';frame.tabIndex=-1;
    Object.assign(frame.style,{width:'1280px',height:'800px',position:'fixed',left:'-20000px',visibility:'hidden'});
    const finish=()=>{
      clearTimeout(deadline);window.removeEventListener('message',receive);frame.remove();
    };
    const deadline=setTimeout(()=>{finish();reject(Error('Diagram rendering timed out.'));},15000);
    const receive=event=>{
      if(event.source!==frame.contentWindow||event.origin!=='null')return;
      if(event.data==='ready'){frame.contentWindow.postMessage(source,'*');return;}
      finish();
      const {svg,width,height}=event.data||{};
      if(typeof svg!=='string'||svg.length>4000000||![width,height].every(x=>Number.isFinite(x)&&x>0&&x<=20000)){
        reject(Error('Could not render this Mermaid source. Check syntax and diagram size.'));return;
      }
      // Never insert third-party SVG markup or event handlers into the owner DOM.
      const output=diagramRoot(width,height,'Mermaid diagram').root;
      diagramElement(output,'image',{x:0,y:0,width,height,href:'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg)});
      resolve(output);
    };
    window.addEventListener('message',receive);
    frame.srcdoc=`<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src data: 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
      <body><script src="data:text/javascript;base64,${bundle}"><\/script><script>
      window.addEventListener('message',async event=>{
        if(event.source!==parent)return;
        try{
          mermaid.initialize({startOnLoad:false,securityLevel:'strict',maxEdges:400,maxTextSize:30000,htmlLabels:false,flowchart:{htmlLabels:false}});
          const result=await mermaid.render('hhDiagram',event.data);
          const node=new DOMParser().parseFromString(result.svg,'image/svg+xml').documentElement;
          const box=node.viewBox.baseVal;
          const width=Math.ceil(box.width||node.width.baseVal.value),height=Math.ceil(box.height||node.height.baseVal.value);
          node.setAttribute('width',width);node.setAttribute('height',height);
          parent.postMessage({svg:new XMLSerializer().serializeToString(node),width,height},'*');
        }catch{parent.postMessage({error:true},'*');}
      },{once:true});
      parent.postMessage('ready','*');
      <\/script>`;
    document.body.append(frame);
  });
}

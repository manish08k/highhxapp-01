async function openImageStudio(){
  await loadWorkspaceScript('capture_editor.js');await loadWorkspaceScript('capture_export.js');
  if($('#image-studio'))return;
  const {panel,body}=WorkspaceSupport.dialog('image-studio','Image studio');
  const el=highhElement,bar=(...children)=>el('div',{className:'project-toolbar',children});
  const msg=el('output'),btn=(name,fn)=>highhButton(name,async()=>{try{await fn();}catch(e){msg.textContent=e.message;}});
  const field=(name,type='text',value='')=>el('input',{attrs:{type,value,placeholder:name,'aria-label':name}});
  const select=(name,items)=>{
    const node=el('select',{attrs:{'aria-label':name}});
    items.forEach(item=>node.add(new Option(item,item)));return node;
  };
  function surface(w,h){
    if(!(w>0&&h>0&&w*h<=16000000&&w<=16384&&h<=16384))throw Error('Choose dimensions up to 16 megapixels and 16,384 pixels per side.');
    return el('canvas',{attrs:{width:w,height:h}});
  }
  const context=c=>c.getContext('2d');
  function copy(image){const out=surface(image.width,image.height);context(out).drawImage(image,0,0);return out;}
  const canvas=surface(960,640),stage=el('div',{className:'art-stage',children:[canvas]});
  const tool=select('Tool',['brush','eraser','select','crop','move','mask out','mask in','clone','rectangle','circle','arrow','gradient','text','sample']);
  const color=field('Ink','color','#bf7755'),end=field('Gradient end','color','#171d28'),size=field('Brush size','number',12);
  const label=field('Text layer'),layerList=el('div'),width=field('Width','number',960),height=field('Height','number',640);
  const defaults={Exposure:0,Contrast:100,Saturation:100,Red:0,Green:0,Blue:0,Shadows:0,Whites:255,Midpoint:128,Blur:0,Sharpen:0};
  const adjustments=el('section'),controls={},undo=[],redo=[];
  let layers=[],index=0,selection=null,stroke=null,clone=null,frame=0;
  const layer=(image,name)=>({image,name,alpha:1,blend:'source-over',visible:true,group:'',tone:{...defaults},mask:null});
  const current=()=>layers[index];
  const snapshot=()=>({layers,index,selection});
  function save(){
    undo.push(snapshot());redo.length=0;
    while(undo.length>1&&undo.length*canvas.width*canvas.height>36000000)undo.shift();
    if(undo.length>48)undo.shift();
  }
  function travel(from,to){
    if(!from.length)return;
    to.push(snapshot());({layers,index,selection}=from.pop());refresh();
  }
  function change(props,record=true){
    if(record)save();
    layers=layers.map((item,i)=>index===i?{...item,...props}:item);render();
  }
  function toneImage(src,t){
    if(Object.keys(defaults).every(k=>defaults[k]===t[k]))return src;
    const out=copy(src),ctx=context(out),w=out.width,h=out.height;
    const img=ctx.getImageData(0,0,w,h),d=img.data,channels=[t.Red,t.Green,t.Blue];
    const curve=new Float32Array(256);
    for(let x=0;x<256;x++){
      const v=Math.min(1,Math.max(0,(x*2**t.Exposure-t.Shadows)/Math.max(1,t.Whites-t.Shadows)));
      curve[x]=((v+4*v*(1-v)*(t.Midpoint-128)/255)-.5)*t.Contrast*2.55+127.5;
    }
    for(let i=0;i<d.length;i+=4){
      const gray=curve[d[i]]*.2126+curve[d[i+1]]*.7152+curve[d[i+2]]*.0722;
      for(let c=0;c<3;c++)d[i+c]=gray+(curve[d[i+c]]-gray)*t.Saturation/100+channels[c];
    }
    if(t.Sharpen||t.Blur){
      const raw=new Uint8ClampedArray(d),temp=new Float32Array(d.length),r=t.Blur||1;
      for(let axis=0;axis<2;axis++){
        const stride=axis?4*w:4,n=axis?h:w,lines=axis?w:h;
        for(let line=0;line<lines;line++)for(let c=0;c<3;c++){
          const base=line*(axis?4:4*w)+c,input=axis?temp:raw;
          const read=k=>input[base+Math.min(n-1,Math.max(0,k))*stride];
          let sum=0;for(let k=-r;k<=r;k++)sum+=read(k);
          for(let k=0;k<n;k++){
            const i=base+k*stride,avg=sum/(2*r+1);
            if(axis)d[i]=(t.Blur?avg:raw[i])+t.Sharpen/100*(raw[i]-avg);
            else temp[i]=avg;
            sum+=read(k+r+1)-read(k-r);
          }
        }
      }
    }
    ctx.putImageData(img,0,0);return out;
  }
  const cache=new WeakMap();
  function paint(target,preview=false){
    const ctx=context(target);ctx.clearRect(0,0,target.width,target.height);
    for(const item of layers){
      if(!item.visible)continue;
      let image=cache.get(item);
      if(!image){
        image=toneImage(item.image,item.tone);
        if(item.mask){
          image=copy(image);const c=context(image);c.globalCompositeOperation='destination-in';c.drawImage(item.mask,0,0);c.globalCompositeOperation='source-over';
        }
        cache.set(item,image);
      }
      ctx.save();ctx.globalAlpha=item.alpha;ctx.globalCompositeOperation=item.blend;ctx.drawImage(image,0,0);ctx.restore();
    }
    if(preview&&selection){
      const {x,y,w,h}=selection;
      ctx.save();ctx.strokeStyle='#fff';ctx.strokeRect(x,y,w,h);ctx.setLineDash([6,6]);ctx.strokeStyle='#222';ctx.strokeRect(x,y,w,h);ctx.restore();
    }
  }
  function render(){cancelAnimationFrame(frame);frame=requestAnimationFrame(()=>paint(canvas,true));}
  const opacity=field('Opacity','range',100),blend=select('Blend',['source-over','multiply','screen','overlay','darken','lighten','difference','color','luminosity']);
  const group=field('Layer group');
  function refresh(){
    const item=current();
    if(item.caption)label.value=item.caption.text;
    if(canvas.width!==item.image.width||canvas.height!==item.image.height){canvas.width=item.image.width;canvas.height=item.image.height;}
    width.value=canvas.width;height.value=canvas.height;
    opacity.value=item.alpha*100;blend.value=item.blend;group.value=item.group;
    for(const k in controls){controls[k].value=item.tone[k];controls[k].nextSibling.textContent=item.tone[k];}
    layerList.replaceChildren(...layers.map((r,i)=>{
      const pick=btn((r.group?r.group+' / ':'')+r.name+(r.mask?' ◐':''),()=>{index=i;refresh();});
      pick.setAttribute('aria-pressed',index===i);
      return bar(pick,btn(r.visible?'Hide':'Show',()=>{index=i;change({visible:!r.visible});refresh();}));
    }).reverse());
    msg.textContent=canvas.width+' × '+canvas.height+' · '+layers.length+' layers';render();
  }
  for(const [k,v] of Object.entries(defaults)){
    const node=controls[k]=field(k,'range',v);
    const [min,max,step]=({Exposure:[-3,3,.1],Blur:[0,20,1],Sharpen:[0,200,1],Shadows:[0,127,1],Whites:[128,255,1],Midpoint:[65,191,1],Contrast:[0,200,1],Saturation:[0,200,1]})[k]||[-100,100,1];
    node.min=min;node.max=max;node.step=step;node.value=v;
    node.onchange=()=>{change({tone:{...current().tone,[k]:+node.value}});node.nextSibling.textContent=node.value;};
    adjustments.append(el('label',{text:k,children:[node,el('output',{text:v})]}));
  }
  opacity.onchange=()=>change({alpha:+opacity.value/100});blend.onchange=()=>change({blend:blend.value});
  group.onchange=()=>{change({group:group.value.trim()});refresh();};
  function add(image,name){
    save();layers=[...layers,layer(image,name)];index=layers.length-1;refresh();
  }
  function transform(op){
    function apply(image){
      const dest=copy(image),editor=Object.create(ScreenshotEditor.prototype);
      editor.canvas=dest;editor.ctx=context(dest);
      if(op.transform==='resize')surface(op.width,op.height);
      editor.apply(op);return dest;
    }
    const next=layers.map(r=>({...r,caption:null,image:apply(r.image),mask:r.mask&&apply(r.mask)}));
    save();layers=next;selection=null;refresh();
  }
  function clip(ctx){
    if(!selection)return;
    const {x,y,w,h}=selection;ctx.beginPath();ctx.rect(x,y,w,h);ctx.clip();
  }
  const point=e=>ScreenshotEditor.prototype.point.call({canvas},e);
  function drawStroke(s,b){
    const {a,kind,base,mask}=s,live=['brush','eraser','mask out','mask in','clone'].includes(kind);
    const image=live?s.image:copy(base),ctx=context(image),w=Math.max(1,Math.min(500,+size.value||1));
    ctx.save();clip(ctx);
    if(live){
      ctx.lineCap='round';ctx.lineJoin='round';ctx.lineWidth=w;ctx.strokeStyle=color.value;
      if(kind==='eraser'||kind==='mask out')ctx.globalCompositeOperation='destination-out';
      if(kind==='clone'){
        ctx.beginPath();ctx.arc(b.x,b.y,w/2,0,Math.PI*2);ctx.clip();ctx.drawImage(base,a.x-clone.x,a.y-clone.y);
      }else{
        ctx.beginPath();ctx.moveTo(s.prev.x,s.prev.y);ctx.lineTo(b.x+.01,b.y);ctx.stroke();
      }
      s.prev=b;
    }else if(kind==='move') {
      ctx.clearRect(0,0,image.width,image.height);ctx.drawImage(base,b.x-a.x,b.y-a.y);
    }else if(kind==='gradient'){
      const grad=ctx.createLinearGradient(a.x,a.y,b.x,b.y);grad.addColorStop(0,color.value);grad.addColorStop(1,end.value);
      ctx.fillStyle=grad;ctx.fillRect(0,0,image.width,image.height);
    }else{
      const editor=Object.assign(Object.create(ScreenshotEditor.prototype),{canvas:image,ctx});
      editor.apply({kind,a,b,color:color.value,width:w,text:label.value});
    }
    ctx.restore();
    if(kind==='text')change({image,caption:{a,b,color:color.value,width:w,text:label.value},name:label.value},false);
    else change(mask?{mask:image}:{image,caption:null},false);
  }
  canvas.onpointerdown=e=>{
    if(e.button!==0||stroke)return;
    const a=point(e),kind=tool.value;
    if(kind==='sample'){
      const pixel=context(canvas).getImageData(a.x,a.y,1,1).data;
      color.value='#'+[...pixel.slice(0,3)].map(v=>v.toString(16).padStart(2,'0')).join('');return;
    }
    if(kind==='clone'&&(e.altKey||!clone)){clone=a;msg.textContent='Clone source set. Paint to retouch. Option-click to reset.';return;}
    if(kind==='text'){
      if(!label.value){msg.textContent='Enter text before placing it.';return;}
      add(surface(canvas.width,canvas.height),label.value);
    }else if(!['select','crop'].includes(kind))save();
    const mask=kind.startsWith('mask'),base=current().image;
    const image=copy(mask?current().mask||base:base);
    if(mask&&!current().mask){const ctx=context(image);ctx.fillStyle='white';ctx.fillRect(0,0,image.width,image.height);}
    stroke={a,prev:a,base,kind,mask,image};canvas.setPointerCapture(e.pointerId);
    if(!['select','crop'].includes(kind))drawStroke(stroke,a);
  };
  canvas.onpointermove=e=>{
    if(!stroke)return;
    const b=point(e);
    if(['select','crop'].includes(stroke.kind)){selection=ScreenshotEditor.prototype.bounds({a:stroke.a,b});render();}
    else drawStroke(stroke,b);
  };
  canvas.onpointerup=e=>{
    if(!stroke)return;
    const completed=stroke,{kind,a}=completed;stroke=null;
    if(kind==='crop')transform({kind,a,b:point(e),color:'#000',width:1});
    if(!['select','crop','brush','eraser','clone','mask in','mask out'].includes(kind))drawStroke({...completed},point(e));
    if(kind==='select'){selection=ScreenshotEditor.prototype.bounds({a,b:point(e)});if(!selection.w||!selection.h)selection=null;}
    refresh();
  };
  canvas.onpointercancel=()=>{stroke=null;refresh();};
  const files=field('Open as layers','file'),batch=field('Batch apply current adjustments','file');
  for(const input of [files,batch]){input.accept='image/*';input.multiple=true;}
  const format=select('Export format',['png','jpeg','webp','gif']);
  async function output(image,name){
    let blob;
    if(format.value==='gif'){
      const gif=new CaptureGIF(image.width,image.height);gif.add(context(image).getImageData(0,0,image.width,image.height).data);blob=gif.blob();
    }else blob=await new Promise(resolve=>image.toBlob(resolve,'image/'+format.value,.95));
    if(blob?.type!=='image/'+format.value)throw Error('This encoder is unavailable. Choose PNG.');
    downloadCanvasFile(blob,name+'.'+format.value);
  }
  async function load(input){
    const tone=current().tone;
    try{
      for(const file of input.files){
        const bitmap=await createImageBitmap(file);
        try{
          if(input===batch){await output(toneImage(copy(bitmap),tone),file.name+'-processed');continue;}
          if(layers.length===1&&layers[0].name==='Empty'&&!undo.length){layers=[layer(copy(bitmap),file.name)];refresh();}
          else{
            const out=surface(canvas.width,canvas.height),scale=Math.min(1,out.width/bitmap.width,out.height/bitmap.height);
            context(out).drawImage(bitmap,0,0,bitmap.width*scale,bitmap.height*scale);add(out,file.name);
          }
        }finally{bitmap.close();}
      }
    }catch(e){msg.textContent=e.message;}finally{input.value='';}
  }
  files.onchange=()=>load(files);batch.onchange=()=>load(batch);
  function editText(){
    if(!current().caption)throw Error('Choose an untransformed text layer.');
    if(!label.value.trim())throw Error('Enter text.');
    const {a,b}=current().caption,base=surface(canvas.width,canvas.height);
    save();drawStroke({kind:'text',a,base},b);refresh();
  }
  function keyOut(){
    const image=current().image,mask=current().mask?copy(current().mask):copy(image),ctx=context(mask);
    const pixels=context(image).getImageData(0,0,image.width,image.height).data,data=ctx.getImageData(0,0,image.width,image.height);
    const rgb=color.value.slice(1).match(/../g).map(x=>parseInt(x,16));
    for(let i=0;i<pixels.length;i+=4){
      if(!current().mask)data.data[i+3]=255;
      if(Math.hypot(pixels[i]-rgb[0],pixels[i+1]-rgb[1],pixels[i+2]-rgb[2])<45)data.data[i+3]=0;
    }
    ctx.putImageData(data,0,0);change({mask});refresh();
  }
  function reorder(step){
    const next=index+step;if(!layers[next])return;
    save();layers=layers.slice();[layers[index],layers[next]]=[layers[next],layers[index]];index=next;refresh();
  }
  const side=el('aside',{children:[el('h3',{text:'Layers'}),layerList,bar(btn('Add',()=>add(surface(canvas.width,canvas.height),'Paint')),btn('Raise',()=>reorder(1)),btn('Lower',()=>reorder(-1)),btn('Remove',()=>{
    if(layers.length<2)return;
    save();layers=layers.filter((_,i)=>i!==index);index=Math.max(0,index-1);refresh();
  })),bar(group,btn('Toggle group',()=>{
    const target=current();if(!target.group)throw Error('Name a layer group first.');
    save();layers=layers.map(r=>r.group===target.group?{...r,visible:!target.visible}:r);refresh();
  })),bar(opacity,blend),bar(btn('Remove ink color from background',keyOut),btn('Clear mask',()=>{change({mask:null});refresh();})),
    el('h3',{text:'Adjustments'}),adjustments,bar(btn('Mono',()=>{change({tone:{...current().tone,Saturation:0}});refresh();}),btn('Reset',()=>{change({tone:{...defaults}});refresh();})),
    el('label',{text:'Batch export with current adjustments ',children:[batch]})]});
  body.append(imageBatchPanel());
  body.append(bar(el('label',{text:'Open layers ',children:[files]}),btn('Undo',()=>travel(undo,redo)),btn('Redo',()=>travel(redo,undo)),format,
    btn('Export',async()=>{const image=surface(canvas.width,canvas.height);paint(image);await output(image,'composition');})),
    bar(tool,color,end,size,label,btn('Update text',editText),btn('Deselect',()=>{selection=null;render();}),width,height,btn('Resize',()=>transform({transform:'resize',width:Math.floor(+width.value),height:Math.floor(+height.value)})),
      ...['rotate','flip-horizontal','flip-vertical'].map(transformName=>btn(transformName,()=>transform({transform:transformName})))),
    el('div',{className:'art-workbench',children:[stage,side]}),msg);
  layers=[layer(surface(canvas.width,canvas.height),'Empty')];refresh();
}

function imageBatchPanel(){
  const panel=document.createElement('details');
  panel.innerHTML=`<summary>HIGHHX Media · optimize and package images</summary>
    <p>Choose, drop or paste up to 200 still images in batches of 20. Sources and ZIPs are stored in _assets. Each archive includes a quality and duplicate report.</p>
    <div class="project-toolbar">
      <label>Images <input name="files" type="file" multiple accept="image/*,.heic,.heif,.pdf,.svg"></label>
      <label>Output <select name="fmt"><option>WEBP</option><option>PNG</option><option>JPEG</option><option>AVIF</option><option>TIFF</option><option>BMP</option></select></label>
      <label>Quality <input name="quality" type="number" min="1" max="100" value="82"></label>
      <label>Minimum RGBA PSNR (dB) <input name="min_psnr" type="number" min="10" max="80" placeholder="Optional auto quality"></label>
      <label>Decode limit per worker (MP) <input name="max_mp" type="number" min="1" max="16" value="16"></label>
      <label>Concurrent encodes <select name="workers"><option>1</option><option>2</option></select></label>
      <label>Max bytes per image <input name="target" type="number" min="1" placeholder="Optional"></label>
      <label>Long edges in pixels <input name="sizes" value="1600,800,320"></label>
      <label>Crop bounds <input name="crop" placeholder="left,top,right,bottom"></label>
      <label>Clockwise <select name="rotate"><option>0</option><option>90</option><option>180</option><option>270</option></select></label>
      <label>Flip <select name="flip"><option value="">None</option><option>horizontal</option><option>vertical</option></select></label>
      <label>Effect <select name="effect"><option value="">None</option><option>sharpen</option><option>enhance</option><option>grayscale</option><option>denoise</option><option>equalize</option><option>vivid</option><option>blur</option><option value="white-key">Remove whites (transparent)</option><option value="green-key">Remove green screen (transparent)</option></select></label>
      <label>ICC profile <select name="profile"><option>strip</option><option>keep</option><option>srgb</option></select></label>
      <label>Watermark <input name="watermark" maxlength="128"></label>
      <label>Watermark position <select name="watermark_position"><option>bottom-right</option><option>bottom-left</option><option>center</option><option>top-right</option><option>top-left</option></select></label>
      <label>Opacity (%) <input type="number" name="watermark_opacity" min="1" max="100" value="100"></label>
      <label>Opaque PNG palette <input name="palette" type="number" min="2" max="256" placeholder="Optional 2–256 colors"></label>
      <label><input type="checkbox" name="lossless"> Lossless codec</label>
      <label><input type="checkbox" name="icons"> ICO, PNG icons and web manifest</label>
      <label><input type="checkbox" name="sprites"> 128 px sprite strip and CSS</label>
    </div><div data-actions></div><output role="status"></output><div data-jobs></div>`;
  const get=name=>panel.querySelector('[name="'+name+'"]'),status=panel.querySelector('output'),jobs=panel.querySelector('[data-jobs]');
  const request=(action,fields={})=>api('/api/background_jobs',{action,kind:'images',...fields});
  const control=(text,fn)=>RoomUI.button(text,async e=>{
    const b=e.currentTarget;b.disabled=true;
    try{await fn();}catch(error){status.textContent=error.message;}finally{b.disabled=false;}
  });
  let timer,files=[];
  const selection=RoomUI.node('section'),picker=RoomUI.node('select');
  picker.setAttribute('aria-label','Image to compare');
  const rows=RoomUI.node('div'),scan=control('Find exact duplicates',async()=>{
    if(!files.length||files.length>20)throw Error('Choose 1–20 files.');
    const snapshot=files,hashes=new Map(),duplicates=new Set();
    if(!crypto.subtle)throw Error('Use localhost or HTTPS for local file hashing.');
    for(const file of snapshot){
      if(file.size>32*1024**2)throw Error('File exceeds 32 MiB.');
      const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await file.arrayBuffer())),v=>v.toString(16).padStart(2,'0')).join('');
      if(snapshot!==files)return;
      if(hashes.has(sha)){
        duplicates.add(file);
        rows.append(RoomUI.node('p',file.name+' matches '+hashes.get(sha).name));
      }else hashes.set(sha,file);
    }
    status.textContent=duplicates.size+' exact duplicate(s) in selection';
    if(duplicates.size)rows.append(control('Remove duplicate selections',()=>{
      if(files===snapshot)select(files.filter(file=>!duplicates.has(file)));
    }));
  });
  const pack=control('Optimize GIF, SVG or PDF to ZIP',async()=>{
    if(!files.length||files.length>20||files.some(file=>!file.size||file.size>32*1024**2||!/[.](gif|svg|pdf)$/i.test(file.name)))
      throw Error('Select 1–20 GIF, SVG or PDF files up to 32 MiB each.');
    const names=[];
    for(const file of files){
      status.textContent='Saving '+file.name;
      names.push((await upload(file)).name);
    }
    await request('enqueue',{kind:'media-package',payload:{names}});
    status.textContent='Format-preserving optimization queued';await refresh();
  });
  const folder=RoomUI.node('input');folder.type='file';folder.multiple=true;folder.hidden=true;
  if('webkitdirectory' in folder){
    folder.webkitdirectory=true;
    folder.onchange=()=>{
      const images=Array.from(folder.files).filter(f=>/[.](png|jpe?g|bmp|tiff?|heic|heif|avif|webp|gif)$/i.test(f.name));
      if(images.length)select(images);else status.textContent='No supported images found.';
      folder.value='';
    };
    selection.append(folder,control('Choose image folder',()=>folder.click()));
  }
  if(navigator.clipboard?.read)selection.append(control('Paste images',async()=>{
    const items=await navigator.clipboard.read(),images=[];
    for(const item of items){
      const type=item.types.find(t=>['image/png','image/jpeg','image/webp'].includes(t));
      if(type)images.push(new File([await item.getType(type)],'clipboard-'+(images.length+1)+'.'+type.slice(6),{type}));
    }
    if(!images.length)throw Error('Clipboard has no supported images.');
    select(images);
  }));
  selection.append(picker,scan,pack,RoomUI.node('p','GIF, SVG and PDF packaging runs separately from still image settings. Use static SVG up to 5 MiB and unlocked PDFs. Rewriting PDFs can invalidate signatures.'),rows);
  panel.querySelector('[data-actions]').before(selection);

  const select=source=>{
    files=Array.from(source);
    rows.replaceChildren();comparison.replaceChildren();
    picker.replaceChildren(...files.map((file,i)=>new Option((i+1)+' · '+file.name,i)));
    status.textContent=files.length+' selected · '+files.map(f=>f.name).join(', ');
  };
  get('files').onchange=()=>select(get('files').files);
  panel.tabIndex=0;
  panel.ondragover=e=>e.preventDefault();
  panel.ondrop=e=>{e.preventDefault();e.stopPropagation();select(e.dataTransfer.files);};
  panel.onpaste=e=>{if(e.clipboardData.files.length){e.preventDefault();e.stopPropagation();select(e.clipboardData.files);}};
  const settings=()=>Object.fromEntries(Array.from(panel.querySelectorAll('[name]:not([name=files])'),f=>[f.name,f.type==='checkbox'?f.checked:f.value]));
  async function refresh(){
    clearTimeout(timer);
    if(!panel.open||!panel.isConnected)return;
    try{
      const expanded=new Set([...jobs.querySelectorAll('details[open]')].map(d=>d.dataset.job));
      const rows=(await request('list')).filter(j=>['images','media-package','inbox-image'].includes(j.kind));
      jobs.replaceChildren();
      for(const row of rows){
        const line=RoomUI.node('p',row.state+' · '+row.progress+'% · '+row.detail+' ');
        if(row.result){
          if(row.result.files){
            const info=RoomUI.node('details'),r=row.result;info.dataset.job=row.id;info.open=expanded.has(row.id);
            info.append(RoomUI.node('summary',r.count+' exports · '+r.original.toLocaleString()+' source bytes · '+
              r.encoded.toLocaleString()+' output bytes · '+r.bytes.toLocaleString()+' ZIP bytes · '+r.duplicates+' duplicate source(s)'));
            for(const item of r.files)info.append(RoomUI.node('p',item.source+' → '+item.file+
              (item.width?' · '+item.width+' × '+item.height:'')+' · '+item.output.toLocaleString()+' bytes · '+
              (100*(1-item.output/item.input)).toFixed(1)+'% reduction'+(item.duplicate_of?' · matches '+item.duplicate_of:'')));
            line.append(info);
          }
          if(row.result.source)line.append(RoomUI.node('span',row.result.source+' · '));
          const link=RoomUI.node('a','Download '+row.result.name);
          link.href='/asset/'+encodeURIComponent(row.result.name);link.download=row.result.name;line.append(link);
        }else if(row.state!=='cancelling'){
          const action=['failed','cancelled'].includes(row.state)?'retry':'cancel';
          line.append(control(action,async()=>{await request(action,{id:row.id});await refresh();}));
        }
        jobs.append(line);
      }
      if(rows.some(r=>['queued','running','cancelling'].includes(r.state)))timer=setTimeout(refresh,1200);
      else if(watch.open)timer=setTimeout(refresh,10000);
    }catch(error){status.textContent=error.message;}
  }
  const watch=RoomUI.node('details'),watchInfo=RoomUI.node('p');
  const showWatch=async(action='status')=>{
    const payload={action};
    if(action==='enable'){
      if(!confirm('Automatically process existing and new images in _media-inbox? Outputs go into _assets and can be shared with workspace readers. Only format, quality and largest edge apply.'))return;
      const {sizes,options}=parameters();
      Object.assign(payload,{size:Math.max(...sizes),quality:options.quality,fmt:options.fmt});
    }
    const result=await api('/api/image_watch',payload),cfg=result.settings;
    watchInfo.textContent=result.folder+' · '+(cfg?cfg.fmt+' · quality '+cfg.quality+' · maximum '+cfg.size+' px':'Off')+' '+result.error;
    await refresh();
  };
  watch.append(RoomUI.node('summary','Watch image inbox'),RoomUI.node('p','Runs while HIGHHXAPP is open. Drop still images up to 32 MiB in the folder below. Only new or changed files are queued. Disabling leaves queued jobs intact.'),watchInfo,
    control('Watch with current output settings',()=>showWatch('enable')),control('Disable watcher',()=>showWatch('disable')),control('Refresh inbox jobs',()=>showWatch()));
  panel.append(watch);
  watch.ontoggle=()=>{if(watch.open)showWatch().catch(e=>watchInfo.textContent=e.message);};
  panel.ontoggle=refresh;
  function parameters(){
    const {icons,sprites,sizes,workers,...options}=settings();
    for(const k of ['quality','rotate','max_mp','watermark_opacity','palette'])options[k]=Number(options[k]);
    for(const k of ['target','watermark','crop','effect','flip'])if(!options[k])delete options[k];
    if(options.target)options.target=Number(options.target);
    if(options.palette&&(options.fmt!=='PNG'||options.lossless))throw Error('Palette reduction requires PNG and lossless disabled.');
    if(options.lossless&&['JPEG','AVIF'].includes(options.fmt))throw Error('Choose a lossless output format.');
    if(options.min_psnr)options.min_psnr=Number(options.min_psnr);else delete options.min_psnr;
    if(options.crop)options.crop=options.crop.split(',').map(Number);
    const edges=sizes.split(',').map(Number);
    if(!edges.length||edges.length>8||edges.some(v=>!Number.isInteger(v)||v<1||v>8192))
      throw Error('Use up to eight sizes between 1 and 8192 pixels.');
    return {icons,sprites,sizes:edges,workers:Number(workers),options};
  }
  const comparison=RoomUI.node('section');
  panel.append(comparison);
  panel.querySelector('[data-actions]').append(control('Compare selected image',async()=>{
    const file=files[Number(picker.value)];
    if(!file||file.size>32*1024*1024)throw Error('Choose an image up to 32 MiB.');
    const {options,sizes}=parameters();
    comparison.replaceChildren();
    status.textContent='Preparing comparison…';
    const {name}=await upload(file);
    const result=await api('/api/image_preview',{name,options,size:Math.max(...sizes)});
    const stats=result.stats;
    status.textContent=stats.input.toLocaleString()+' → '+stats.output.toLocaleString()+' bytes · '+
      (100*(1-stats.output/stats.input)).toFixed(1)+'% reduction · '+stats.width+' × '+stats.height+' · '+
      (stats.identical_pixels?'Identical transformed pixels':stats.rgba_psnr_db+' dB RGBA PSNR')+
      (stats.quality?' · quality '+stats.quality:'');
    const pair=RoomUI.node('div');pair.className='image-comparison';
    for(const [key,label] of [['before','Original'],['after','Encoded']]){
      const image=RoomUI.node('img'),figure=RoomUI.node('figure');
      image.alt=label;image.src='data:image/png;base64,'+result[key];
      figure.append(image,RoomUI.node('figcaption',label));pair.append(figure);
    }
    const meta=RoomUI.node('details');
    const scrub=RoomUI.node('div'),range=RoomUI.node('input'),label=RoomUI.node('label','Reveal encoded image ');
    range.type='range';range.min=0;range.max=100;range.value=50;
    const base=RoomUI.node('img'),overlay=RoomUI.node('img');
    base.alt='Source';overlay.alt='Encoded comparison';base.src='data:image/png;base64,'+result.before;
    overlay.src='data:image/png;base64,'+result.after;
    scrub.style.cssText='position:relative;max-width:960px;margin:auto;background:#888';
    base.style.cssText='width:100%;display:block;max-height:50vh;object-fit:contain';
    overlay.style.cssText='position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#888';
    range.oninput=()=>{
      overlay.style.clipPath='inset(0 '+(100-range.value)+'% 0 0)';
      range.setAttribute('aria-valuetext',range.value+'% encoded');
    };
    range.oninput();scrub.append(base,overlay);label.append(range);
    const detail=RoomUI.node('p',result.source.width+' × '+result.source.height+' '+result.source.format+
      ' · '+result.source.mode+' · '+(result.source.icc||'No embedded ICC profile')+' · SHA-256 '+stats.sha256);
    detail.style.overflowWrap='anywhere';
    const exifSearch=RoomUI.node('input');exifSearch.type='search';exifSearch.placeholder='Filter EXIF';
    exifSearch.setAttribute('aria-label','Filter source EXIF');
    const data=RoomUI.node('pre');
    exifSearch.oninput=()=>{
      data.textContent=Object.entries(result.exif).filter(([name,value])=>(name+' '+value).toLowerCase().includes(exifSearch.value.toLowerCase()))
        .map(([name,value])=>name+' · '+value).join('\n')||'No matching EXIF fields.';
    };
    exifSearch.oninput();meta.append(RoomUI.node('summary','Source metadata'),detail,exifSearch,data);
    comparison.append(pair,label,scrub,meta);

  }));
  const presets=RoomUI.node('select');
  presets.setAttribute('aria-label','Image presets');
  const readPresets=()=>{
    const old=store.get('image-batch-preset',null);
    return store.get('image-batch-presets',old?[{name:'Previous preset',settings:old}]:[]);
  };
  function refreshPresets(selected){
    presets.replaceChildren(new Option('Select preset',''));
    for(const row of readPresets())presets.add(new Option(row.name,row.name,false,row.name===selected));
  }
  refreshPresets();
  panel.querySelector('[data-actions]').append(presets,control('Save preset',()=>{
    parameters();
    const name=prompt('Preset name',presets.value)?.trim();
    if(!name)return;
    if(name.length>80)throw Error('Use up to 80 characters.');
    const rows=readPresets();
    if(rows.some(row=>row.name===name)&&!confirm('Replace this preset?'))return;
    if(!store.set('image-batch-presets',[{name,settings:settings()},...rows.filter(r=>r.name!==name)]))
      throw Error('Cannot save presets on this device.');
    refreshPresets(name);status.textContent='Preset saved';
  }),control('Load preset',()=>{
    const preset=readPresets().find(r=>r.name===presets.value)?.settings;
    if(!preset)throw Error('Choose a saved preset.');
    for(const key of Object.keys(settings()))if(Object.hasOwn(preset,key)){
      const input=get(key);input[input.type==='checkbox'?'checked':'value']=preset[key];
    }
    status.textContent='Loaded '+presets.value;
  }),control('Delete preset',()=>{
    if(!presets.value)throw Error('Choose a saved preset.');
    if(!confirm('Delete this preset?'))return;
    if(!store.set('image-batch-presets',readPresets().filter(r=>r.name!==presets.value)))
      throw Error('Cannot update presets on this device.');
    refreshPresets();status.textContent='Preset deleted';
  }),control('Create ZIP',async()=>{
    if(!files.length||files.length>200||files.some(f=>!f.size||f.size>32*1024*1024))throw Error('Choose 1–200 images up to 32 MiB each.');
    if(files.length>20&&!confirm('Create '+Math.ceil(files.length/20)+' ZIPs with up to 20 images each?'))return;
    const {icons,sprites,sizes,workers,options}=parameters();
    const selected=files;
    let queued=0;
    for(let i=0;i<selected.length;i+=20){
      const names=[];
      try{
        for(const file of selected.slice(i,i+20)){
          status.textContent='Saving '+(i+names.length+1)+' of '+selected.length+' · '+file.name;
          names.push((await upload(file)).name);
        }
        await request('enqueue',{payload:{names,options,icons,sprites,workers,sizes}});
        queued++;
      }catch(error){
        if(selected===files)select(selected.slice(i));
        await refresh();throw Error(queued+' batches queued. '+error.message);
      }
    }
    status.textContent=queued+' batch(es) queued';await refresh();
  }));
  return panel;
}

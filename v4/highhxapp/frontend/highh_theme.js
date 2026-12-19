/* Semantic colour palettes bridge existing workspace controls onto the HIGHH theme. */
const HIGHH_PALETTES={
  luxury:{label:'Luxury Minimal',light:['#F8F5EF','#F2EEE6','#FFFFFF','#111111','#615B50','#8C681F','#C5A572'],dark:['#111111','#181715','#1F1D19','#F8F5EF','#BFB6A5','#D9B985','#C5A572']},
  'old-money':{label:'Old Money',light:['#F5F0E6','#ECE7DB','#FFFCF5','#302820','#655D50','#315C49','#B89B72'],dark:['#192D25','#203B30','#284439','#F5F0E6','#CCC2B3','#D1B58A','#B89B72']},
  streetwear:{label:'Modern Streetwear',light:['#E8E8E8','#DFDFDF','#FFFFFF','#080808','#505050','#466200','#C4F542'],dark:['#080808','#151515','#292929','#E8E8E8','#B5B5B5','#C4F542','#C4F542']},
  quiet:{label:'Quiet Luxury',light:['#FAF8F5','#F1EAE2','#FFFFFF','#171717','#62564B','#72543B','#D6C5B3'],dark:['#171717','#211E1A','#2A2521','#FAF8F5','#D6C5B3','#D6C5B3','#58483C']},
  royal:{label:'Royal Premium',light:['#FFFFF0','#F4F0DC','#FFFFFF','#101C32','#555B69','#826317','#D4AF37'],dark:['#101C32','#172740','#203451','#FFFFF0','#C1CADD','#E2C260','#D4AF37']},
  oled:{label:'OLED Black',force:'dark',dark:['#000000','#0D0D0D','#171717','#FFFFFF','#B7B7B7','#D4D4D4','#8D8D8D']},
  paper:{label:'Pure Light',force:'light',light:['#FAFAFA','#F2F2F4','#FFFFFF','#17181B','#53545A','#3C5381','#7594C4']},
  graphite:{label:'Graphite',light:['#F1F2F4','#E7E9ED','#FFFFFF','#22242A','#575C65','#455E91','#6F82A1'],dark:['#1D2027','#242830','#2B303A','#F4F5F7','#B8C0CE','#ADC2F1','#8296BF']},
  mono:{label:'Monochrome',light:['#F5F5F5','#EDEDED','#FFFFFF','#161616','#565656','#444444','#8C8C8C'],dark:['#101010','#1A1A1A','#262626','#F2F2F2','#BBBBBB','#DFDFDF','#B0B0B0']}
};
// Palette keys are stored independently of existing light/dark and accent preferences.
const HIGHHX_BODY_FONTS={'Default':'inherit','System':'system-ui,sans-serif','Editorial':'var(--hh-font-serif)','Code':'var(--hh-font-mono)','Georgia':'Georgia,serif','Verdana':'Verdana,sans-serif'};
const HighhTheme={
  media:matchMedia('(prefers-color-scheme: dark)'),
  key(){const key=store.get('highh-palette','luxury');return Object.hasOwn(HIGHH_PALETTES,key)?key:'luxury';},
  apply(){
    const root=document.documentElement;
    const palette=HIGHH_PALETTES[this.key()];
    const mode=palette.force||(S.theme==='auto'?(this.media.matches?'dark':'light'):S.theme);
    const custom=store.get('custom-colors-'+mode,null);
    const values=Array.isArray(custom)&&custom.length===7&&custom.every(x=>/^#[0-9a-f]{6}$/i.test(x))
      ?custom:palette[mode]||palette.light||palette.dark;
    const face=store.get('note-body-face','Default');
    root.dataset.customBodyFont=String(face!=='Default'&&Object.hasOwn(HIGHHX_BODY_FONTS,face));
    root.style.setProperty('--hh-body-face',HIGHHX_BODY_FONTS[face]||'inherit');
    const slots=['canvas','navigation','surface','ink','secondary','accent','brand'];
    slots.forEach((slot,index)=>root.style.setProperty('--hh-'+slot,values[index]));
    root.dataset.highh=this.key();
    root.dataset.highhMode=mode;
    root.dataset.highhTexture=store.get('highh-texture','plain');
    root.dataset.highhDocument=store.get('highh-document-font','sans');
    root.style.colorScheme=mode;
    applyAccent();
  },
  bind(dialog){
    const layout=dialog.querySelector('#workspaceLayout');
    if(!layout)return;
    const section=layout.closest('section');
    if(!section||section.querySelector('.hh-theme-grid'))return;
    const panel=highhElement('div',{className:'hh-theme-settings'});
    panel.append(highhElement('h5',{text:'Color palette'}));
    const options=highhElement('div',{className:'hh-theme-grid',attrs:{'aria-label':'Theme palette'}});
    for(const [key,item] of Object.entries(HIGHH_PALETTES)){
      const button=highhButton(item.label,()=>{
        store.set('highh-palette',key);
        for(const mode of ['light','dark'])store.set('custom-colors-'+mode,null);
        this.apply();
        for(const item of options.children)item.setAttribute('aria-pressed',String(item===button));
      },{className:'hh-theme-choice',pressed:this.key()===key});
      const swatches=highhElement('span',{className:'hh-theme-swatches',attrs:{'aria-hidden':'true'}});
      for(const color of [(item.light||item.dark)[0],(item.light||item.dark)[3],(item.light||item.dark)[6]]){
        const swatch=highhElement('i');swatch.style.backgroundColor=color;swatches.append(swatch);
      }
      button.prepend(swatches);options.append(button);
    }
    panel.append(options);
    const select=(label,key,items)=>{
      const input=highhElement('select',{attrs:{'aria-label':label}});
      for(const [value,text] of items)input.add(new Option(text,value));
      input.value=store.get(key,items[0][0]);
      input.onchange=()=>{store.set(key,input.value);this.apply();};
      return highhElement('label',{className:'hh-theme-field',children:[highhElement('span',{text:label}),input]});
    };
    panel.append(select('Dashboard texture','highh-texture', [['plain','Matte'],['grain','Fine grain'],['paper','Paper'],['satin','Satin'],['metal','Brushed metal'],['fabric','Fabric']]),
      select('Document typography','highh-document-font',[['sans','Inter'],['editorial','Editorial serif'],['playfair','Playfair Display if installed'],['cormorant','Cormorant Garamond if installed']]));
    panel.append(workspaceAppearancePanel(),workspaceKeyPanel());
    section.append(panel);
  }
};
HighhTheme.apply();
HighhTheme.media.addEventListener('change',()=>HighhTheme.apply());
new MutationObserver(()=>HighhTheme.apply()).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});

function workspaceAppearancePanel(){
  const group=highhElement('details'),fields=highhElement('div',{className:'hh-theme-settings'});
  group.append(highhElement('summary',{text:'Custom colors and document type'}),fields);
  const mode=highhElement('select',{attrs:{'aria-label':'Color scheme to customize'}});
  for(const option of ['light','dark'])mode.add(new Option(option==='light'?'Light':'Dark',option));
  mode.value=document.documentElement.dataset.highhMode||'light';
  const slots=['Canvas','Sidebar','Surface','Text','Secondary text','Accent','Brand'];
  const swatches=slots.map(title=>{
    const input=highhElement('input',{attrs:{type:'color','aria-label':title}});
    fields.append(highhElement('label',{className:'hh-theme-field',children:[title,input]}));
    return input;
  });
  const font=highhElement('select',{attrs:{'aria-label':'Note body typeface'}});
  for(const key of Object.keys(HIGHHX_BODY_FONTS))font.add(new Option(key,key));
  font.value=store.get('note-body-face','Default');
  font.onchange=()=>{store.set('note-body-face',font.value);HighhTheme.apply();document.querySelectorAll('#blocks textarea').forEach(fit);};
  const notice=highhElement('output',{attrs:{role:'status'}});
  const controls=highhElement('div',{className:'project-toolbar'});
  const load=()=>{
    const palette=HIGHH_PALETTES[HighhTheme.key()];
    const values=store.get('custom-colors-'+mode.value,null)||palette[mode.value]||HIGHH_PALETTES.luxury[mode.value];
    swatches.forEach((input,i)=>input.value=values[i]);
    contrast();
  };
  const contrast=()=>{
    const values=swatches.map(c=>_lum(_hex2rgb(c.value)));
    const ratios=[];
    for(const fg of values.slice(3,5))for(const bg of values.slice(0,3))
      ratios.push((Math.max(fg,bg)+.05)/(Math.min(fg,bg)+.05));
    const minimum=Math.min(...ratios);
    notice.textContent='Minimum text contrast '+minimum.toFixed(2)+' to 1'+(minimum<4.5?' · Increase contrast before saving.':'');
    return minimum>=4.5;
  };
  for(const input of swatches)input.oninput=contrast;
  mode.onchange=load;load();
  controls.append(highhButton('Apply custom colors',()=>{
    if(!contrast())return;
    if(store.set('custom-colors-'+mode.value,swatches.map(input=>input.value))){
      HighhTheme.apply();notice.textContent='Saved for '+mode.value+' mode. A separate accent preference takes precedence.';
    }
  }),highhButton('Use preset colors',()=>{
    store.set('custom-colors-'+mode.value,null);HighhTheme.apply();load();
  }));
  fields.prepend(mode);
  fields.append(notice,controls,highhElement('label',{className:'hh-theme-field',children:['Note body typeface',font]}));
  return group;
}

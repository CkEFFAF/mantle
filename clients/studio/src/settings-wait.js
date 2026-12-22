// What a settings page shows before its own module and data arrive: the real heading, then the shape
// of the page, so nothing jumps when the content replaces it. Also the one file mark used everywhere.
const skBar=(w,h=12)=>`<i style="width:${w};height:${h}px"></i>`;
const skRow=(tile=true)=>`<div class="skrow">${tile?'<i class="sktile"></i>':''}<span>${skBar('38%')}${skBar('22%',10)}</span>${skBar('56px')}</div>`;
const skBox=(n,tile)=>`<div class="skbox">${skRow(tile).repeat(n)}</div>`;
const skTabs=n=>`<div class="sktabs">${skBar('72px').repeat(n)}</div>`;
const SKELETON={
  files:()=>`<div class="skbox"><div class="skrow"><span>${skBar('30%')}${skBar('100%',6)}</span></div></div>${skBar('220px',30)}${skBox(5,true)}`,
  memory:()=>`${skTabs(5)}<div class="sksplit">${skBox(5,false)}${skBox(3,false)}</div>`,
  cards:()=>`${skTabs(4)}<div class="skgrid">${skBox(2,true).repeat(4)}</div>`,
  rows:()=>`${skBox(3,false)}${skBox(4,true)}`,
  chart:()=>`<div class="skgrid three">${skBox(1,false).repeat(3)}</div>${skBar('100%',180)}${skBox(3,false)}`,
};
const waitPage=(title,sub,shape,label)=>mgH(title,sub)+`<div class="mgsk" role="status" aria-busy="true"><span class="sr-only">${label}</span><div aria-hidden="true">${SKELETON[shape]()}</div></div>`;

const FILE_KINDS=[['pdf','pdf'],['sheet','xls xlsx csv tsv ods numbers'],['slides','ppt pptx key odp'],['doc','doc docx odt rtf pages'],['text','md txt tex bib log'],
  ['image','png jpg jpeg gif webp svg bmp tif tiff heic'],['media','mp4 mov avi mkv webm mp3 wav m4a flac ogg'],['model','pt pth ckpt safetensors onnx h5 npy npz pkl'],['zip','zip tar gz tgz 7z rar xz bz2'],
  ['code','py js ts jsx tsx json yaml yml toml sh c h cpp hpp cu rs go java rb sql html css ipynb xml']];
const FILE_KIND=new Map(FILE_KINDS.flatMap(([kind,names])=>names.split(' ').map(name=>[name,kind])));
function fileMark(name) {
  const ext=/\.([a-z0-9]{1,8})$/i.exec(String(name))?.[1].toLowerCase()||'';
  const label=({ipynb:'NB',jpeg:'JPG',xlsx:'XLS',pptx:'PPT',docx:'DOC',webp:'WEB',tiff:'TIF',heic:'HEI',json:'{ }',yaml:'YML',toml:'TML',html:'HTM',webm:'WEB',flac:'FLA'})[ext]||(ext.length>3?'':ext.toUpperCase());
  return `<span class="fmark fk-${FILE_KIND.get(ext)||'other'}" aria-hidden="true"><svg viewBox="0 0 28 34" width="28" height="34"><path class="pg" d="M4 1h14l9 9v20a3 3 0 0 1-3 3H4a3 3 0 0 1-3-3V4a3 3 0 0 1 3-3z"/><path class="fd" d="M18 1v6a3 3 0 0 0 3 3h6z"/></svg><b>${esc(label)}</b></span>`;
}

// Styles only the library, channel and device pages need. Those pages wait for them, so nothing shows unstyled.
let pagesCss=null;
const settingsCss=()=>pagesCss??=new Promise(done=>{
  const link=Object.assign(document.createElement('link'),{rel:'stylesheet',href:'/studio/settings-pages.css?v=__PAGES_CSS__'});
  link.onload=done;
  link.onerror=()=>{pagesCss=null;link.remove();done()};
  document.head.append(link);
});

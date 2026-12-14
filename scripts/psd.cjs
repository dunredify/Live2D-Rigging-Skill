'use strict';
// PSD v1, 8-bit RGBA and normal compositing only. See references/psd.md.
const fs = require('node:fs'), path = require('node:path');
const assert = require('node:assert/strict'), crypto = require('node:crypto');
const {parseArgs} = require('node:util');
const {readPSD} = require('./psd_read.cjs');
const cat = chunks => Buffer.concat(chunks);
const ascii = text => Buffer.from(text, 'ascii');
const u8 = n => Buffer.from([n]);
function i16(n) { const b = Buffer.alloc(2); b.writeInt16BE(n); return b; }
function i32(n) { const b = Buffer.alloc(4); b.writeInt32BE(n); return b; }
function sized(b) { return cat([i32(b.length), b]); }
function align(b, unit=2) { return cat([b, Buffer.alloc((unit - b.length%unit) % unit)]); }
function nameBlock(s) {
  const str = ascii(s.replace(/[^ -~]/g, '_').slice(0, 255));
  return align(cat([u8(str.length), str]), 4);
}
function tag(key, value) { return cat([ascii('8BIM'+key), sized(value)]); }
function resource(id, value) {
  return cat([ascii('8BIM'), i16(id), i16(0), i32(value.length), align(value)]);
}
const hash = b => crypto.createHash('sha256').update(b).digest('hex');

// PackBits runs never cross a scanline. Encode a literal as two literals if
// needed so each layer channel ends on a word boundary, even for strict readers.
function pack(planes, w, h) {
  if (!w || !h) return i16(0);
  const lengths = Buffer.alloc(2 * h * planes.length);
  const buf = Buffer.allocUnsafe(planes.length * h * (2 * w + 4));
  let pos = 0, index = 0, split = -1, splitRow = -1;
  for (const pixels of planes) for (let y = 0; y < h; ++y) {
    const off = pos, start = y*w, end = start+w;
    let x = start;
    while (x < end) {
      if (x+2 < end && pixels[x]===pixels[x+1] && pixels[x]===pixels[x+2]) {
        let count = 3;
        while (count<128 && x+count<end && pixels[x+count]===pixels[x]) count++;
        buf[pos++] = 257-count;
        buf[pos++] = pixels[x];
        x += count;
      } else {
        const left = x++;
        while (x<end && x-left<128) {
          if (x+2<end && pixels[x]===pixels[x+1] && pixels[x]===pixels[x+2]) break;
          x++;
        }
        if (x-left>=2) { split=pos; splitRow=index; }
        buf[pos++]=x-left-1;
        pixels.copy(buf, pos, left, x);
        pos+=x-left;
      }
    }
    lengths.writeUInt16BE(pos-off, index);
    index+=2;
  }
  if (pos%2) {
    assert(split>=0);
    const n=buf[split];
    buf.copyWithin(split+3, split+2, pos);
    buf[split]=0;
    buf[split+2]=n-1;
    pos++;
    lengths.writeUInt16BE(lengths.readUInt16BE(splitRow)+1, splitRow);
  }
  return cat([i16(1),lengths,buf.subarray(0,pos)]);
}

// The flattened image in a transparent RGB PSD is stored against a white
// matte. The separate editable layer channels retain straight, unmodified RGBA.
function planar(rgba, whiteMatte=false) {
  const n=rgba.length/4;
  const R=Buffer.allocUnsafe(n),G=Buffer.allocUnsafe(n),B=Buffer.allocUnsafe(n),A=Buffer.allocUnsafe(n);
  for (let p=0,i=0; p<n; ++p,i+=4) {
    const a=A[p]=rgba[i+3];
    if (whiteMatte && a<255) {
      R[p]=255-Math.round((255-rgba[i])*a/255);
      G[p]=255-Math.round((255-rgba[i+1])*a/255);
      B[p]=255-Math.round((255-rgba[i+2])*a/255);
    } else { R[p]=rgba[i]; G[p]=rgba[i+1]; B[p]=rgba[i+2]; }
  }
  return [R,G,B,A];
}

function encodePSD(doc, merged) {
  const {width,height,layers}=doc;
  const header=cat([ascii('8BPS'),i16(1),Buffer.alloc(6),i16(4),i32(height),i32(width),i16(8),i16(3)]);
  const res=cat([i32(144<<16),i16(1),i16(1)]);
  const resources=cat([resource(1005,cat([res,res])),resource(1024,i16(layers.findIndex(l=>!l.section && l.draw)))]);
  const records=[], payload=[];
  for (const [idx,l] of layers.entries()) {
    const {name,section=0,x=0,y=0,w=0,h=0,visible,mask}=l;
    const packed=l.data ? planar(l.data).map(p=>pack([p],w,h)) : Array(4).fill(i16(0));
    const channels=packed.map((p,k)=>cat([i16(k===3 ? -1 : k),i32(p.length)]));
    const extra=cat([
      i32(0),i32(0),nameBlock(name),
      tag('luni', cat([i32(name.length),Buffer.from(name,'utf16le').swap16()])),
      tag('lyid',i32(idx+1)),
      section ? tag('lsct',section===3?i32(3):cat([i32(section),ascii('8BIMpass')])) : Buffer.alloc(0),
    ]);
    const flags=8|(visible?0:2)|(section?16:0);
    records.push(cat([i32(y),i32(x),i32(y+h),i32(x+w),i16(4),...channels,ascii('8BIMnorm'),
      u8(l.opacity??255),u8(mask?1:0),u8(flags),u8(0),sized(extra)]));
    payload.push(...packed);
  }
  const layerInfo=align(cat([i16(-layers.length), ...records,...payload]));
  const layerMask=cat([sized(layerInfo),i32(0)]);
  return cat([header,i32(0),sized(resources),sized(layerMask),pack(planar(merged,true),width,height)]);
}


// Retain editable pixels within the declared crop, discarding only transparent margins.
function crop(rgba,w,h,source,id) {
  let x=w,y=h,r=0,b=0;
  for(let i=3,p=0;i<rgba.length;i+=4,++p){
    if(!rgba[i])continue;
    const u=p%w,v=Math.floor(p/w);
    x=Math.min(x,u); y=Math.min(y,v); r=Math.max(r,u+1); b=Math.max(b,v+1);
  }
  assert(r>x && b>y,'Empty layer: '+id);
  if(source) {
    const {x:left,y:top,w:width,h:height}=source;
    assert([left,top,width,height].every(Number.isSafeInteger) &&
      left>=0 && top>=0 && left<=x && top<=y && left+width>=r && top+height>=b &&
      left+width<=w && top+height<=h,'Bad source rectangle: '+id);
    x=left; y=top; r=x+width; b=y+height;
  }
  const data=Buffer.allocUnsafe(4*(r-x)*(b-y));
  for(let v=y;v<b;v++)rgba.copy(data,4*(v-y)*(r-x),4*(v*w+x),4*(v*w+r));
  return {data,x,y,w:r-x,h:b-y};
}

function fromManifest(filename,PNG) {
  const {width,height,items}=JSON.parse(fs.readFileSync(filename,'utf8').replace(/^\uFEFF/,''));
  assert([width,height].every(v=>Number.isInteger(v) && v>0 && v<=30000) && width*height<=67108864,'Bad PSD size');
  assert(Array.isArray(items) && items.length,'Empty input');
  const root=fs.realpathSync(path.dirname(filename));
  const ids=new Set(), layers=[];
  if(items.some(i=>'z' in i)) {
    assert(items.every(i=>Number.isSafeInteger(i.z)),'Supply z for every layer or none');
    items.sort((a,b)=>a.z-b.z);
  }
  let lastBase,group;
  const close=()=>layers.push({name:group,section:2,visible:true});
  for(const item of items){
    const {id,file,name=id,folder='Artwork',visible=true,opacity=1}=item;
    const mask=item.clipBy??item.mask??null;
    assert([id,name,folder].every(v=>typeof v==='string' && v.trim() && !v.includes('\0')),'Expected names and ID');
    assert(!ids.has(id.toLowerCase()),'Duplicate layer: '+id);
    ids.add(id.toLowerCase());
    assert(typeof visible==='boolean' && Number.isFinite(opacity) && opacity>=0 && opacity<=1,'Bad visibility: '+id);
    assert(item.looseMask==null || item.looseMask===mask,'Choose one mask layout before export: '+id);
    assert(!item.blendMode || ['normal','norm'].includes(item.blendMode),'Only normal compositing: '+id);
    if(group!==folder){
      if(group)close();
      group=folder;
      layers.push({name:'</Layer group>',section:3,visible:true});
      lastBase=null;
    }
    if(mask!==null)assert(mask && mask===lastBase,'Clips must immediately follow their base in the same folder: '+id);
    else lastBase=id;
    assert(typeof file==='string' && !file.includes(':') && !file.includes('\\') && !file.split('/').includes('..')
      && !path.isAbsolute(file) && /\.png$/i.test(file),'Bad relative PNG path: '+id);
    const src=path.resolve(root,file);
    assert(src.startsWith(root+path.sep) && fs.realpathSync(src)===src,'Linked or external file: '+id);
    const buf=fs.readFileSync(src);
    if('sha256' in item)assert.equal(hash(buf),item.sha256,'PNG hash mismatch: '+id);
    assert(buf.readUInt32BE(16)*buf.readUInt32BE(20)<=67108864 && buf[24]===8,'Expected 8-bit PNG within size limit: '+id);
    const {data,width:w,height:h}=PNG.sync.read(buf);
    let pixels;
    if(w===width && h===height && (item.x??0)===0 && (item.y??0)===0){
      pixels=crop(data,w,h,item.source,id);
    }else{
      const {x,y}=item;
      assert(Number.isSafeInteger(x) && Number.isSafeInteger(y) && w<=30000 && h<=30000 &&
        x<width && y<height && x+w>0 && y+h>0,'Crop requires integer x/y overlapping the canvas: '+id);
      assert(data.some((v,i)=>i%4===3 && v),'Empty layer: '+id);
      pixels={data,w,h,x,y};
    }
    layers.push({id,name,folder,mask,visible,opacity:Math.round(opacity*255),...pixels});
  }
  close();
  assert(layers.length<=32767,'Too many layer records for PSD v1');
  return {width,height,layers};
}

function flatten({width,height,layers}) {
  const output=Buffer.alloc(width*height*4);
  const work=[];
  for (const l of [...layers].reverse()) {
    if (l.section===1 || l.section===2) work.push(l.visible);
    else if (l.section===3) work.pop();
    else l.draw=l.visible && work.every(Boolean);
  }
  assert.equal(work.length,0,'Unbalanced sections');
  for (let k=0; k<layers.length; k++) {
    const base=layers[k];
    if (base.section || base.mask || !base.draw) continue;
    const {x,y,w,h}=base;
    let color=base.data;
    if (layers[k+1]?.mask) color=Buffer.from(color);
    for (let j=k+1; j<layers.length && layers[j].mask; ++j) {
      const layer=layers[j];
      if (!layer.draw) continue;
      const x0=Math.max(x,layer.x), y0=Math.max(y,layer.y);
      const x1=Math.min(x+w,layer.x+layer.w), y1=Math.min(y+h,layer.y+layer.h);
      for (let v=y0; v<y1; ++v) for (let u=x0; u<x1; ++u) {
        const a=4*((v-y)*w+u-x), b=4*((v-layer.y)*layer.w+u-layer.x);
        if (!color[a+3]) continue;
        const mix=layer.data[b+3]*layer.opacity/(255*255);
        for (let c=0; c<3; ++c) color[a+c]=Math.round(color[a+c]*(1-mix)+layer.data[b+c]*mix);
      }
    }
    for (let v=Math.max(y,0); v<Math.min(y+h,height); ++v) {
      for (let u=Math.max(0,x); u<Math.min(x+w,width); ++u) {
        const a=4*((v-y)*w+u-x), b=4*(v*width+u);
        if (color[a+3]===0 || !base.opacity) continue;
        const front=color[a+3]*base.opacity/255, back=output[b+3]*(1-front/255), opacity=front+back;
        for (let c=0; c<3; ++c) output[b+c]=Math.round((color[a+c]*front+output[b+c]*back)/opacity);
        output[b+3]=Math.round(opacity);
      }
    }
  }
  return output;
}

function main(){
  const {positionals:[file,target,...other],values:opts}=parseArgs({allowPositionals:true,options:{
    verify:{type:'boolean'},help:{type:'boolean'},
    show:{type:'string',multiple:true,default:[]},hide:{type:'string',multiple:true,default:[]}
  }});
  if(opts.help || !file || !target || other.length){
    console.log('node psd.cjs Layers.json output.psd [--verify] [--show ID] [--hide ID]');
    process.exitCode=opts.help?0:2;
    return;
  }
  const {PNG}=require('pngjs');
  const input=path.resolve(file),out=path.resolve(target);
  assert(/\.psd$/i.test(out),'Expected .psd destination');
  const prefix=out.slice(0,-4);
  const switches=new Map([...opts.show.map(id=>[id,true]),...opts.hide.map(id=>[id,false])]);
  assert(switches.size===opts.show.length+opts.hide.length,'Repeated switches');
  if(!opts.verify)for(const f of [out,prefix+'.png',prefix+'.verify.json',...(switches.size?[prefix+'.state.png']:[])])
    assert(!fs.existsSync(f),'Already exists: '+f);
  const doc=fromManifest(input,PNG);
  const {width,height,layers}=doc, merged=flatten(doc);
  for(const id of switches.keys())assert(layers.some(l=>l.id===id),'Unknown switch: '+id);
  assert(merged.some((v,i)=>i%4===3&&v),'Default composite is empty');
  if(!opts.verify)fs.writeFileSync(out,encodePSD(doc,merged),{flag:'wx'});
  const reread=fs.readFileSync(out);
  const parsed=readPSD(reread);
  assert.equal(parsed.width,width);
  assert.equal(parsed.height,height);
  assert.equal(parsed.layers.length,layers.length);
  const report={file:path.basename(out),bytes:reread.length,sha256:hash(reread),width,height,
    rasters:0,groups:0,clips:0,visible:0,hidden:0,layers:[]};
  for (const [idx,a] of parsed.layers.entries()) {
    const b=layers[idx];
    assert.equal(a.name,b.name);
    assert.equal(a.section,b.section||0);
    assert.equal(a.visible,b.visible);
    assert.equal(Boolean(a.mask),Boolean(b.mask));
    if (a.section===1 || a.section===2) report.groups++;
    if (a.section) continue;
    for (const prop of ['x','y','w','h']) assert.equal(a[prop],b[prop],a.name);
    assert(a.data.equals(b.data), 'RGBA mismatch: '+b.id);
    report.rasters++;
    if (a.mask) report.clips++;
    if (b.draw) report.visible++; else report.hidden++;
    a.id=b.id;
    assert.equal(a.opacity,b.opacity);
    report.layers.push({id:b.id,folder:b.folder,visible:b.draw,clip:b.mask,opacity:a.opacity/255,rect:[a.x,a.y,a.w,a.h],rgbaSha256:hash(a.data)});
  }
  const recomposed=flatten(parsed);
  assert(merged.equals(recomposed),'Visible PSD layers differ from source PNG stack');
  const expected=planar(recomposed,true);
  assert(parsed.merged.every((p,i)=>p.equals(expected[i])),'Embedded PSD preview mismatch');
  function save(suffix,data) {
    if(opts.verify)return;
    const target=prefix+suffix+'.png';
    fs.writeFileSync(target,PNG.sync.write({width,height,data}),{flag:'wx'});
    const actual=fs.readFileSync(target);
    assert(PNG.sync.read(actual).data.equals(data));
    return hash(actual);
  }
  report.mergedSha256=save('',recomposed);
  if(switches.size){
    for(const stack of [doc,parsed])for(const layer of stack.layers)
      if(switches.has(layer.id))layer.visible=switches.get(layer.id);
    const alternate=flatten(parsed);
    assert(flatten(doc).equals(alternate),'Switched layers differ');
    report.switches=Object.fromEntries(switches);
    report.stateChanged=!alternate.equals(merged);
    report.stateSha256=save('.state',alternate);
  }
  report.checks={layerRGBA:true,clippingAndVisibility:true,sectionOrder:true,
    recomposition:true,embeddedWhiteMatte:true};
  if(!opts.verify)fs.writeFileSync(prefix+'.verify.json',JSON.stringify(report,null,2)+'\n',{flag:'wx'});
  const {layers:_,...summary}=report;
  console.log(JSON.stringify(summary,null,2));
}
try{main()}catch(e){console.error('PSD failed:',e.message);process.exitCode=1}

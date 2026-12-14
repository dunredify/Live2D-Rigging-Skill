// Offline visual check of normal-blend ArtMeshes from cubism_core.py.
import fs from 'node:fs'
import path from 'node:path'
import {createHash} from 'node:crypto'
import {createRequire} from 'node:module'
import {parseArgs} from 'node:util'
import {fileURLToPath} from 'node:url'
const json=file=>JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/,''))
export async function prepareRaster(manifest,frame,sharp){
 const root=fs.realpathSync(path.dirname(manifest))
 const local=rel=>{
  if(path.isAbsolute(rel)||rel.includes(':')||rel.includes('\\')||rel.split('/').includes('..'))throw Error('Bad path: '+rel)
  const file=path.resolve(root,rel)
  if(!file.startsWith(root+path.sep)||fs.realpathSync(file)!==file)throw Error('Use a regular local resource: '+rel)
  return file
 }
 const refs=json(manifest).FileReferences
 const hash=createHash('sha256').update(fs.readFileSync(local(refs.Moc))).digest('hex')
 if(hash!==frame.mocSha256)throw Error('Core frame and model do not match')
 const textures=[]
 for(const rel of refs.Textures)textures.push(await sharp(local(rel)).toColourspace('srgb').ensureAlpha().raw().toBuffer({resolveWithObject:true}))
 return function raster(values={}){
  const {origin,pixelsPerUnit:ppu,size}=frame.canvas
  const box=values.box?values.box.split(',').map(Number):[0,0,...size]
  const width=Number(values.width??Math.min(1024,size[0])),scale=width/box[2]
  if(box.length!==4||!box.every(Number.isFinite)||box[2]<=0||box[3]<=0||!Number.isInteger(width)||width<1||width>8192||Math.round(box[3]*scale)<1||Math.round(box[3]*scale)>8192||width*box[3]*scale>33554432)throw Error('Invalid crop or output size')
  for(const d of frame.drawables){
   if(!textures[d.texture])throw Error('Missing texture for '+d.id)
   if(d.visible&&((d.flags&3)||d.multiplyColor.slice(0,3).some(n=>Math.abs(n-1)>1e-5)||d.screenColor.slice(0,3).some(n=>Math.abs(n)>1e-5)))throw Error('Unsupported blend or color adjustment on '+d.id+'. Check with a compatible renderer.')
  }
  function render(bg=[0,0,0,0]){
   const [left,top,w,h]=box,W=Math.round(w*scale),H=Math.round(h*scale),pixels=W*H
   const data=Buffer.alloc(pixels*4),clip=Buffer.alloc(pixels),marked=new Uint32Array(pixels)
   for(let j=0;j<data.length;j+=4){data[j]=bg[0];data[j+1]=bg[1];data[j+2]=bg[2];data[j+3]=bg[3]}
   const list=frame.drawables
   let seq=0
   function paint(d,mask){
     const {indices:ix,positions,uv,opacity}=d
     if(opacity<.0005)return
     const {data:texture,info:{width:s,height:tHeight}}=textures[d.texture]
     seq++
     const xy=positions.map((v,i)=>scale*(i%2?origin[1]-ppu*v-top:origin[0]+ppu*v-left)-.5)
     const tex=uv.map((v,i)=>(i%2?(1-v)*tHeight:v*s)-.5)
     for(let j=0;j<ix.length;j+=3){
       const i=ix[j]*2,b=ix[j+1]*2,c=ix[j+2]*2
       const x0=xy[i],y0=xy[i+1],x1=xy[b],y1=xy[b+1],x2=xy[c],y2=xy[c+1]
       const l=Math.max(0,Math.ceil(Math.min(x0,x1,x2))),r=Math.min(W-1,Math.floor(Math.max(x0,x1,x2)))
       const t=Math.max(0,Math.ceil(Math.min(y0,y1,y2))),bt=Math.min(H-1,Math.floor(Math.max(y0,y1,y2)))
       if(l>r||t>bt)continue
       const ax=x1-x0,ay=y1-y0,bx=x2-x0,by=y2-y0,det=ax*by-ay*bx
       if(Math.abs(det)<1e-9)continue
       for(let y=t;y<=bt;y++)for(let x=l;x<=r;x++){
         const u=((x-x0)*by-(y-y0)*bx)/det,v=((y-y0)*ax-(x-x0)*ay)/det
         if(u< -1e-6||v< -1e-6||u+v>1.000001)continue
         const idx=y*W+x
         if(marked[idx]===seq)continue
         marked[idx]=seq
         const sx=Math.max(0,Math.min(s-1,tex[i]*(1-u-v)+u*tex[b]+v*tex[c]))
         const sy=Math.max(0,Math.min(tHeight-1,tex[i+1]*(1-u-v)+u*tex[b+1]+v*tex[c+1]))
         const a=Math.floor(sx),q=Math.floor(sy),fx=sx-a,fy=sy-q
         const p0=(q*s+a)*4,p1=a+1<s?p0+4:p0,p2=q+1<tHeight?p0+s*4:p0,p3=a+1<s?p2+4:p2
         const c0=texture[p0+3]*(1-fx)*(1-fy),c1=texture[p1+3]*fx*(1-fy),c2=texture[p2+3]*(1-fx)*fy,c3=texture[p3+3]*fx*fy,alpha=c0+c1+c2+c3
         if(alpha<.01)continue
         if(mask){clip[idx]=Math.max(clip[idx],Math.round(alpha));continue}
         const f=(d.masks.length?(d.flags&8?1-clip[idx]/255:clip[idx]/255):1)*opacity,src=alpha*f,dst=data[idx*4+3]*(1-src/255),sum=src+dst
         if(sum<.001)continue
         for(let k=0;k<3;k++)data[4*idx+k]=Math.round(((texture[p0+k]*c0+texture[p1+k]*c1+texture[p2+k]*c2+texture[p3+k]*c3)*f+data[idx*4+k]*dst)/sum)
         data[4*idx+3]=Math.min(255,Math.round(sum))
       }
     }
   }
   for(const d of list.slice().sort((a,b)=>a.renderOrder-b.renderOrder)){
      if(!d.visible||d.opacity<=0)continue
      if(d.masks.length){clip.fill(0);for(const m of d.masks)paint(list[m],true)}
      paint(d,false)
   }
   return sharp(data,{raw:{width:W,height:H,channels:4}})
  }

  return render()
 }
}

if(process.argv[1]&&fs.realpathSync(process.argv[1])===fileURLToPath(import.meta.url)){
 const {positionals,values}=parseArgs({allowPositionals:true,options:{
   sharp:{type:'string'},width:{type:'string'},box:{type:'string'},help:{type:'boolean'}
 }})
 if(values.help||positionals.length!==3){
  console.log('node render_core.mjs MODEL.model3.json FRAME.json NEW.png [--width 1024] [--box left,top,width,height] [--sharp MODULE_DIR]')
  process.exit(values.help?0:2)
 }
 const [manifest,input,output]=positionals
 if(!output.toLowerCase().endsWith('.png')||fs.existsSync(output))throw Error('Choose a new .png file')
 const sharp=createRequire(import.meta.url)(values.sharp?path.resolve(values.sharp):'sharp')
 const render=await prepareRaster(manifest,json(input),sharp)
 const png=await render(values).png().toBuffer()
 fs.writeFileSync(output,png,{flag:'wx'})
 console.log('Wrote offline Core preview',output)
}

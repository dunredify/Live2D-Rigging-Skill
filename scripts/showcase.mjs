// Binary Core stream from showcase.py. One model and one texture cache for all shots.
import fs from 'node:fs'
import path from 'node:path'
import {spawn} from 'node:child_process'
import {once} from 'node:events'
import {createRequire} from 'node:module'
import {prepareRaster} from './render_core.mjs'
const require=createRequire(import.meta.url)
const sharp=require('sharp')
const {createCanvas,Path2D,ImageData,GlobalFonts}=require('@napi-rs/canvas')
const [header,out]=process.argv.slice(2)
const {base,plan:p,model,video,formats,frame,fps,count,audio}=JSON.parse(fs.readFileSync(header,'utf8'))
const raster=await prepareRaster(model,base,sharp)
const meshes=base.drawables,n=meshes.length
const packet=Buffer.alloc(n*41+meshes.reduce((a,d)=>a+4*d.positions.length,0))
const formatsPx={'16:9':[1920,1080],'4:3':[1920,1440],'3:4':[1440,1920]}
const font=p.font??['STSong','Source Han Serif CN','Noto Serif CJK SC','Georgia'].find(f=>GlobalFonts.has(f))??'serif'
const cues=p.cues??[]
for(let j=0;j<cues.length;j++){
 const [i,label]=cues[j]
 if(!Number.isSafeInteger(i)||i<0||i>=count||i<=(cues[j-1]?.[0]??-1)||typeof label!=='string')throw Error('Invalid cue '+j)
}
const crop=p.box??[0,0,...base.canvas.size]
if(crop.length!==4||!crop.every(Number.isFinite)||Math.min(crop[2],crop[3])<=0)throw Error('Bad focus box')

function decode(){
 let k=n*41
 for(let j=0;j<n;j++){
   const d=meshes[j]
   d.opacity=packet.readFloatLE(4*j)
   d.renderOrder=packet.readInt32LE(n*4+j*4)
   d.visible=!!(packet[n*8+j]&1)
   for(let i=0;i<4;i++){
     d.multiplyColor[i]=packet.readFloatLE(n*9+16*j+4*i)
     d.screenColor[i]=packet.readFloatLE(n*25+16*j+4*i)
   }
   for(let i=0;i<d.positions.length;i++,k+=4)d.positions[i]=packet.readFloatLE(k)
   if(!Number.isFinite(d.opacity)||!d.positions.every(Number.isFinite))throw Error('Non-finite mesh: '+d.id)
 }
}
const cream='#fffef2',ink='#204b41',jade='#427a61',gold='#f4b26f'
const cos=Math.cos,sin=Math.sin
function layout([W,H],cover){
 if(![W,H].every(v=>Number.isSafeInteger(v)&&v%2===0&&v>=128&&v<=4096))throw Error('Invalid dimensions')
 const cv=createCanvas(W,H),c=cv.getContext('2d'),portrait=H>W
 const U=Math.min(W,H),cx=portrait?W*.5:W*.695,cy=portrait?H*.375:H*.5
 const maxWidth=portrait?W*1.06:W*.654,maxHeight=portrait?H*.74:H
 const [x,y,w,h]=crop,k=Math.min(maxWidth/w,maxHeight/h)
 const startX=x+w/2-cx/k, startY=y+h/2-cy/k
 const left=portrait?0:Math.floor(.366*W)
 const box=[startX+left/k,startY,(W-left)/k,H/k].join(',')
 const quality=cover?1.5:Math.min(1.5,Math.max(1,1620/H))
 const pixelWidth=Math.round((W-left)*quality)
 const actor=createCanvas(pixelWidth,Math.round(H/k*(pixelWidth/((W-left)/k))))
 const ctx=actor.getContext('2d')
 c.lineCap=c.lineJoin='round'
 const shape=(d,col)=>{c.fillStyle=col;c.fill(new Path2D(d))}
 function local(x,y,a,s,draw){
   c.save();c.translate(x,y);c.rotate(a);c.scale(s,s);draw();c.restore()
 }
 function oval(x,y,w,h,fill,a=0,line=0){
   c.beginPath();c.ellipse(x,y,w,h,a,0,Math.PI*2)
   if(line){c.lineWidth=line;c.strokeStyle=fill;c.stroke()}else{c.fillStyle=fill;c.fill()}
 }
 const star=(x,y,s,color)=>local(x,y,.16,s,()=>shape('M0 -1 Q.08 -.1 .78 0 Q.08 .1 0 1 Q-.08 .1 -.78 0 Q-.08 -.1 0 -1',color))
 const leaf=(x,y,s,a,color)=>local(x,y,a,s,()=>{
   shape('M0 0 C-50 -36 -12 -87 10 -100 C10 -73 48 -25 0 0Z',color)
   shape('M0 0 Q-6 -44 7 -81 Q-2 -49 2 -1Z','#fffce494')
 })
 function branch(x,y,s,a,color){
   local(x,y,a,s,()=>{
     shape('M0 0 Q90 -123 115 -333 Q97 -128 0 5',color)
     for(let i=0;i<7;i++){
       const v=.12*(i+1)
       leaf(180*v-65*v*v,-246*v-87*v*v,1.24-.64*v,(i%2?.94:-.94)+.4-v*.16,color)
     }
     leaf(115,-320,.95,.27,color)
   })
 }
 function flower(x,y,s){
   local(x,y,.3,s,()=>{
     for(let i=0;i<6;i++){c.rotate(Math.PI/3);oval(0,-.52,.24,.49,cream)}
     oval(0,0,.27,.27,gold)
   })
 }
 function fit(text,x,y,max,height,color,face,bold=false){
   if(/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u.test(text))face=font
   c.save();c.fillStyle=color;c.textAlign='center';c.textBaseline='middle'
   c.font=(bold?'bold ':'')+height+'px "'+face+'"'
   const factor=Math.min(1,max/Math.max(1,c.measureText(text).width))
   c.translate(x,y);c.scale(factor,factor);c.fillText(text,0,0);c.restore()
 }
 return async index=>{
   const t=index/fps,grad=c.createLinearGradient(0,0,W,H*.63)
   grad.addColorStop(0,'#fff3db');grad.addColorStop(.42,'#e7efe1');grad.addColorStop(1,'#8bbca3')
   c.fillStyle=grad;c.fillRect(0,0,W,H)
   const center=portrait?cx+U*.045:W*.765
   const radius=portrait?U*.59:Math.min(U*.59,W*.316)
   oval(center,cy,radius*1.13,U*.65,'#679f824f')
   for(let i=0;i<2;i++){
     const R=radius*(1+i*.04),b=U*(.54-.06*i),a=.12*i-.06+.04*sin(t*1.2)
     oval(center,cy,R,b,'#ffffebca',a,U*.0015)
     const u=1.4+i*3.2+t*.13,X=R*cos(u),Y=b*sin(u)
     star(center+X*cos(a)-Y*sin(a),cy+X*sin(a)+Y*cos(a),.02*U,cream)
   }
   branch(-.04*W,1.09*H,U*.00087,.37,'#4479618c')
   branch(-.12*U,-.08*H,U*.00091,2.12,'#558268ac')
   branch(W+U*.08,H*.25,U*.00123,3.73,'#315e4c69')
   for(let i=1;i<=39;i++){
     const a=(i*.673+1+.019*t)%1,b=(i*.443+1+.014*t)%1
     const sz=U*(.0017+.00155*cos(i+t))
     oval(a*W,b*H,sz,sz,'#fffef0bd')
   }
   const {data,info}=await raster({box,width:actor.width}).raw().toBuffer({resolveWithObject:true})
   if(info.width!==actor.width||info.height!==actor.height)throw Error('Unexpected raster size')
   let visible=false
   for(let j=3;j<data.length;j+=4)if(data[j]>8){visible=true;break}
   if(!visible)throw Error('Empty character at frame '+index+'. Check plan.box and pose.')
   ctx.putImageData(new ImageData(new Uint8ClampedArray(data.buffer,data.byteOffset,data.byteLength),info.width,info.height),0,0)
   c.imageSmoothingEnabled=true;c.imageSmoothingQuality='high'
   c.drawImage(actor,left,0,W-left,H)
   const titleX=portrait?W*.5:W*.218,titleY=portrait?H*.758:H*.451
   const color=portrait?cream:ink,size=portrait?U*.164:U*.206
   const max=portrait?.82*W:.345*W
   if(portrait){
      const backdrop=c.createLinearGradient(0,H*.575,0,H)
      backdrop.addColorStop(0,'#0e403900');backdrop.addColorStop(.52,'#143f37da');backdrop.addColorStop(1,'#153e35')
      c.fillStyle=backdrop;c.fillRect(0,H*.575,W,H*.425)
   }else{
      leaf(titleX,titleY-U*.145,U*.00054,-.99,jade)
      leaf(titleX,titleY-U*.145,U*.00072,.81,jade)
      star(titleX+max*.515,titleY-size*.44,U*.024,'#d67f67')
      star(titleX+max*.55,titleY-size*.325,U*.011,gold)
   }
   fit(p.title,titleX,titleY,max,size,color,font)
   if(p.alias)fit(p.alias,titleX,titleY+size*.763,max,size*.36,color,'Century Gothic')
   const subY=titleY+size*(p.alias?1.38:.89)
   const label=cues.filter(([i])=>i<=index).at(-1)?.[1]??p.subtitle??'LIVE2D  MODEL  SHOWCASE'
   if(label){
     c.fillStyle=portrait?'#fff6cd99':'#53796388'
     c.fillRect(titleX-max*.44,subY-size*.258,max*.88,Math.max(1,U*.0014))
     fit(label,titleX,subY,max,(label.length<8?.235:.16)*size,color,'Century Gothic',true)
   }
   branch(W+.06*U,H+.08*U,.00083*U,-.96,'#356b53a1')
   flower(W-.062*U,H-.102*U,U*.045)
   flower(W-.034*U,H-.17*U,U*.023)
   return cv
 }
}
const videoSize=p.size??[1280,720]
const movie=video?layout(videoSize,false):null
let encoder,exit
if(video){
 const audioArgs=audio?['-i',audio,'-map','0:v:0','-map','1:a:0','-c:a','copy']:['-an']
 encoder=spawn('ffmpeg',['-v','error','-n','-f','rawvideo','-pix_fmt','rgba','-s',videoSize.join('x'),
   '-r',String(fps),'-i','pipe:0',...audioArgs,'-c:v','libx264','-crf','16','-pix_fmt','yuv420p',
   '-movflags','+faststart',path.join(out,'showcase.mp4')],{stdio:['pipe','ignore','inherit'],windowsHide:true})
 exit=once(encoder,'exit')
}
let used=0,i=0
try{
 for await(const data of process.stdin){
   let offset=0
   while(offset<data.length){
     const take=Math.min(data.length-offset,packet.length-used)
     data.copy(packet,used,offset,offset+take)
     used+=take;offset+=take
     if(used!==packet.length)continue
     used=0
     decode()
     if(!video||i===frame)for(const ratio of formats){
       const paint=layout(formatsPx[ratio],true)
       const canvas=await paint(frame)
       const target=path.join(out,'cover-'+ratio.replace(':','x'))
       const image=sharp(canvas.data(),{raw:{width:canvas.width,height:canvas.height,channels:4}}).removeAlpha()
       await image.clone().png().toFile(target+'.png')
       await image.clone().jpeg({quality:95,chromaSubsampling:'4:4:4'}).toFile(target+'.jpg')
     }
     if(video){
       const cv=await movie(i)
       await new Promise((resolve,reject)=>encoder.stdin.write(cv.data(),e=>e?reject(e):resolve()))
     }
     i++
   }
 }
 if(used||i!==(video?count:1))throw Error('Incomplete frame stream')
}finally{
 if(encoder){encoder.stdin.end();if((await exit)[0]!==0)throw Error('FFmpeg failed')}
}

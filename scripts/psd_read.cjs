'use strict';
// Narrow PSD reader for verifying the RGBA, PackBits, clip and group subset
// emitted by psd.cjs. Stops on unsupported structures or inconsistent lengths.
const assert = require('node:assert/strict');

function readPSD(file) {
  let offset=0;
  const take=n=>{
    assert(Number.isInteger(n) && n>=0 && offset+n<=file.length);
    offset+=n;
    return file.subarray(offset-n,offset);
  };
  const byte=()=>take(1)[0], s16=()=>take(2).readInt16BE();
  const u16=()=>take(2).readUInt16BE(), s32=()=>take(4).readInt32BE();
  const u32=()=>take(4).readUInt32BE(), text=n=>take(n).toString('ascii');
  const skip=()=>take(u32());
  const blockEnd=()=>u32()+offset;

  function pixels(w,h,count) {
    const kind=u16(), size=w*h;
    if (kind===0) return Array.from({length:count},()=>take(size));
    assert.equal(kind,1);
    const lens=Array.from({length:h*count},u16);
    let cursor=0;
    return Array.from({length:count},()=>{
      const data=Buffer.alloc(size);
      for (let y=0;y<h;y++) {
        const end=offset+lens[cursor++];
        let x=y*w;
        while(offset<end) {
          const lead=byte();
          if (lead<128) {
            const n=lead+1;
            take(n).copy(data,x);
            x+=n;
          } else if (lead>128) {
            const n=257-lead;
            data.fill(byte(),x,x+n);
            x+=n;
          }
        }
        assert.equal(x,(y+1)*w);
        assert.equal(offset,end);
      }
      return data;
    });
  }
  assert.equal(text(4),'8BPS');
  assert.equal(u16(),1);
  take(6);
  assert.equal(u16(),4);
  const height=u32(),width=u32();
  assert(width>0 && height>0 && width*height<=67108864);
  assert.equal(u16(),8);
  assert.equal(u16(),3);
  skip();
  const resourcesEnd=blockEnd();
  while(offset<resourcesEnd) {
    assert.equal(text(4),'8BIM');
    u16();
    const name=byte();
    take(name + ((name+1)%2));
    const data=u32();
    take(data+data%2);
  }
  assert.equal(offset,resourcesEnd);
  const lmEnd=blockEnd(),infoEnd=blockEnd();
  const n=-s16();
  assert(n>0);
  const layers=[];
  let depth=0;
  for(let i=0;i<n;i++) {
    const y=s32(),x=s32(),h=s32()-y,w=s32()-x;
    assert(h>=0 && w>=0 && h*w<=67108864);
    assert.equal(u16(),4);
    const channels=Array.from({length:4},()=>({id:s16(),bytes:u32()}));
    assert.deepEqual(channels.map(c=>c.id).sort((a,b)=>a-b),[-1,0,1,2]);
    assert.equal(text(8),'8BIMnorm');
    const opacity=byte();
    const mask=byte();
    const flags=byte(),visible=!(flags&2);
    assert.equal(byte(),0);
    const extraEnd=blockEnd();
    skip(); skip();
    const len=byte();
    let name=text(len),section=0;
    take((4-(len+1)%4)%4);
    while(offset<extraEnd) {
      assert.equal(text(4),'8BIM');
      const tag=text(4), value=skip();
      if (value.length%2) take(1);
      if (tag==='luni') {
        const units=value.readUInt32BE(0);
        assert.equal(value.length,4+2*units);
        name=Buffer.from(value.subarray(4)).swap16().toString('utf16le');
      }
      if (tag==='lsct') {
        section=value.readUInt32BE();
        if(section===3) { depth++; assert.equal(value.length,4); }
        else {
          assert(section===1 || section===2);
          assert.equal(value.subarray(4).toString('ascii'),'8BIMpass');
          depth--;
        }
        assert(depth>=0);
      }
      if (tag==='lyid') assert.equal(value.readUInt32BE(),i+1);
    }
    assert.equal(offset,extraEnd);
    assert.equal(Boolean(flags & 16), Boolean(section));
    layers.push({name,x,y,w,h,channels,section,visible,mask,opacity});
  }
  assert.equal(depth,0);
  let currentBase=null;
  for(const layer of layers) {
    const {w,h}=layer;
    const data=Buffer.alloc(w*h*4);
    for(const {id,bytes} of layer.channels) {
      const end=offset+bytes, c=id<0?3:id;
      const [plane]=pixels(w,h,1);
      assert.equal(offset,end);
      for(let j=0;j<plane.length;j++) data[j*4+c]=plane[j];
    }
    if(layer.section) {
      currentBase=null;
      assert.equal(w*h,0);
    } else {
      if(layer.mask) {
        assert(currentBase);
        layer.mask=currentBase;
      } else currentBase=layer.name;
      layer.data=data;
    }
  }
  assert.equal(offset,infoEnd);
  skip();
  assert.equal(offset,lmEnd);
  const merged=pixels(width,height,4);
  assert.equal(offset,file.length);
  return {width,height,layers,merged};
}
module.exports={readPSD};

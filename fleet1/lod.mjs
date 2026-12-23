// Offline meshoptimizer simplification. Run after sync.py and prepare-runtime.mjs:
// node tools/fleet/lod.mjs [local meshoptimizer package directory]
import fs from 'node:fs/promises';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {fileURLToPath,pathToFileURL} from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
const dir=path.resolve(process.argv[2]||path.join(root,'tools/fleet/deps/node_modules/meshoptimizer'));
const {MeshoptDecoder}=await import(pathToFileURL(path.join(dir,'meshopt_decoder.module.js')));
const {MeshoptSimplifier}=await import(pathToFileURL(path.join(dir,'meshopt_simplifier.module.js')));
await Promise.all([MeshoptDecoder.ready,MeshoptSimplifier.ready]);
const fleet=path.join(root,'web-next/models/fleet'),index=JSON.parse(await fs.readFile(path.join(fleet,'index.json'),'utf8'));
const types={5120:[Int8Array,'getInt8'],5121:[Uint8Array,'getUint8'],5122:[Int16Array,'getInt16'],5123:[Uint16Array,'getUint16'],5125:[Uint32Array,'getUint32'],5126:[Float32Array,'getFloat32']};
const report=[];
for(const [key,asset] of Object.entries(index.assets)){
  let input=path.join(fleet,asset.file);
  // Shared mirrors may omit the generated white variants. Never write through
  // their junction: create a worktree-local, unpainted source under lod instead.
  if(key.startsWith('white-')&&!(await fs.stat(input).catch(()=>null))){
    const source=Object.entries(index.assets).find(([k,a])=>!k.startsWith('white-')&&a.family===asset.family)?.[1];
    if(!source)throw Error('No white source for '+key);
    const original=path.join(fleet,source.file),white=JSON.parse(await fs.readFile(original,'utf8'));
    for(const m of white.materials||[]){const p=m.pbrMetallicRoughness||{};if(p.baseColorTexture){delete p.baseColorTexture;p.baseColorFactor=[.94,.95,.96,1];}delete m.emissiveTexture;}
    white.extras.livesfo.livery='generic-white';
    for(const b of [...white.buffers,...white.images||[]])if(b.uri)b.uri=path.relative(path.join(fleet,'lod/source'),path.resolve(path.dirname(original),b.uri)).replaceAll('\\','/');
    asset.file='lod/source/'+key+'.gltf';input=path.join(fleet,asset.file);
    await fs.mkdir(path.dirname(input),{recursive:true});
    const json=JSON.stringify(white);await fs.writeFile(input,json);asset.sha256=createHash('sha256').update(json).digest('hex');
  }
  const g=JSON.parse(await fs.readFile(input,'utf8')),buffers=[],decoded=new Map();
  for(const b of g.buffers)buffers.push(b.uri?await fs.readFile(path.resolve(path.dirname(input),b.uri)):null);
  function accessor(i){
    const a=g.accessors[i],bv=g.bufferViews[a.bufferView],ext=bv.extensions?.EXT_meshopt_compression;
    let bytes=decoded.get(a.bufferView);
    if(!bytes){
      if(ext){bytes=new Uint8Array(ext.count*ext.byteStride);MeshoptDecoder.decodeGltfBuffer(bytes,ext.count,ext.byteStride,buffers[ext.buffer].subarray(ext.byteOffset||0,(ext.byteOffset||0)+ext.byteLength),ext.mode,ext.filter||'NONE');}
      else bytes=buffers[bv.buffer].subarray(bv.byteOffset||0,(bv.byteOffset||0)+bv.byteLength);
      decoded.set(a.bufferView,bytes);
    }
    const [Type,get]=types[a.componentType],n={SCALAR:1,VEC2:2,VEC3:3,VEC4:4}[a.type],stride=bv.byteStride||ext?.byteStride||n*Type.BYTES_PER_ELEMENT;
    const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength),out=new Type(a.count*n);
    for(let v=0;v<a.count;v++)for(let c=0;c<n;c++)out[v*n+c]=view[get]((a.byteOffset||0)+v*stride+c*Type.BYTES_PER_ELEMENT,true);
    return out;
  }
  let before=0,after=0,offset=0;const chunks=[];
  const bufferIndex=g.buffers.length;
  for(const mesh of g.meshes)for(const primitive of mesh.primitives){
    if(primitive.mode!==undefined&&primitive.mode!==4)continue;
    const indices=Uint32Array.from(accessor(primitive.indices)),positions=Float32Array.from(accessor(primitive.attributes.POSITION));
    const target=Math.max(3,Math.floor(indices.length*.2/3)*3);
    const [result]=MeshoptSimplifier.simplify(indices,positions,3,target,.02,['LockBorder']);
    before+=indices.length/3;after+=result.length/3;
    const packed=Buffer.from(new Uint32Array(result).buffer);chunks.push(packed);
    const viewIndex=g.bufferViews.length;
    g.bufferViews.push({buffer:bufferIndex,byteOffset:offset,byteLength:packed.length,target:34963});offset+=packed.length;
    primitive.indices=g.accessors.length;g.accessors.push({bufferView:viewIndex,componentType:5125,count:result.length,type:'SCALAR'});
  }
  // Keep original quantized vertex attributes, UVs and paint. Only index topology
  // changes, so glTF extras/rig contracts stay intact. Original shared buffers
  // remain dependencies; this reduces triangles, not texture download size.
  for(const b of [...g.buffers,...g.images||[]])if(b.uri)b.uri=path.relative(path.join(fleet,'lod/a'),path.resolve(path.dirname(input),b.uri)).replaceAll('\\','/');
  g.buffers.push({uri:'../g/'+key+'.bin',byteLength:offset});
  const gltf='lod/a/'+key+'.gltf';
  await fs.mkdir(path.join(fleet,'lod/a'),{recursive:true});await fs.mkdir(path.join(fleet,'lod/g'),{recursive:true});
  await fs.writeFile(path.join(fleet,'lod/g/'+key+'.bin'),Buffer.concat(chunks));
  await fs.writeFile(path.join(fleet,gltf),JSON.stringify(g));asset.lodFile=gltf;
  report.push({asset:key,before,after,indexBytes:offset,gltfBytes:Buffer.byteLength(JSON.stringify(g))});
  if(report.length%10===0)console.log(`Simplified ${report.length}/${Object.keys(index.assets).length}`);
}
await fs.writeFile(path.join(fleet,'lod/report.json'),JSON.stringify(report,null,2));
await fs.writeFile(path.join(fleet,'index.json'),JSON.stringify(index,null,2)+'\n');
console.log('LOD complete',report.reduce((s,r)=>({before:s.before+r.before,after:s.after+r.after}),{before:0,after:0}));

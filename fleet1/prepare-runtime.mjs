// No downloads. Supply verified local npm package directories (three r170 and
// meshoptimizer >=0.22), or install tools/fleet/deps from its pinned package.json.
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
const three=path.resolve(process.argv[2]||path.join(root,'tools/fleet/deps/node_modules/three'));
const meshopt=path.resolve(process.argv[3]||path.join(root,'tools/fleet/deps/node_modules/meshoptimizer'));
const out=path.join(root,'web-next/models/fleet/runtime');
const pkg=JSON.parse(fs.readFileSync(path.join(three,'package.json'),'utf8'));
if(pkg.version!=='0.170.0')throw Error('Use three 0.170.0 to match the checked-in renderer');
const files=[
  [three,'examples/jsm/libs/basis/basis_transcoder.js','basis/basis_transcoder.js'],
  [three,'examples/jsm/libs/basis/basis_transcoder.wasm','basis/basis_transcoder.wasm'],
  [three,'examples/jsm/libs/meshopt_decoder.module.js','meshopt_decoder.module.js'],
  [three,'LICENSE','THREE-LICENSE'],[meshopt,'LICENSE.md','MESHOPT-LICENSE.md']
];
// Follow the real module imports rather than assuming the loader's dependency
// list (r170 also needs zstddec for UASTC textures).
const seen=new Set();
function moduleClosure(relative){
  if(seen.has(relative))return;seen.add(relative);
  const source=path.join(three,relative),code=fs.readFileSync(source,'utf8');
  files.push([three,relative,'three/'+relative]);
  for(const match of code.matchAll(/(?:from\s*|import\s*)['"](\.[^'"]+)['"]/g))moduleClosure(path.posix.normalize(path.posix.join(path.posix.dirname(relative),match[1])));
}
moduleClosure('examples/jsm/loaders/KTX2Loader.js');
// Validate all inputs before any output; a partial setup never gets ready.json.
for(const [dir,src] of files)fs.accessSync(path.join(dir,src));
for(const [dir,src,target] of files){
  const dest=path.join(out,target);fs.mkdirSync(path.dirname(dest),{recursive:true});
  fs.copyFileSync(path.join(dir,src),dest);
}
fs.writeFileSync(path.join(out,'ready.json'),JSON.stringify({three:pkg.version,meshoptimizer:JSON.parse(fs.readFileSync(path.join(meshopt,'package.json'),'utf8')).version}));
console.log(`Prepared local MIT runtime: ${out}`);

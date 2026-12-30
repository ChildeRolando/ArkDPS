'use strict';
// The final mixed writer is only a test input for the v7, legacy component
// and full-HP research fixtures. Never append it to the current PC program.
const {execFileSync}=require('node:child_process');
const mixed='9272b9271786672fb9980710ccedb8d5ad540688';
const rc68='bb2aef4a60f3918405b24f700ddaf95e8b5bfb46';
const cache=new Map();
function archivedProbe(name,released=false) {
  if(!/^event_probe_(native_pc|store|autochess|legacy|runtime|android2791)\.js$/.test(name))
    throw Error('unexpected historical probe input');
  const key=(released?rc68:mixed)+':'+name;
  if(!cache.has(key))cache.set(key, execFileSync('git',['show',key],
    {cwd:__dirname,encoding:'utf8',windowsHide:true,maxBuffer:2**21}));
  return cache.get(key);
}
module.exports={archivedProbe};

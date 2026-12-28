'use strict';
// Explicit test-only source assembly. The shared HP entry/leave owner remains
// unchanged; archived research reducers are inserted only for reference gates.
const fs=require('node:fs'),path=require('node:path');
// A historical probe must use the matching insertion points. The simulator,
// reference implementation and all assertions stay in the current tree.
const root=process.env.ARKDPS_PROBE_FIXTURE_ROOT;
const patches=root ? JSON.parse(fs.readFileSync(path.join(root,'tests/experiments/hp_research_patches.json'),'utf8'))
                   : require('./hp_research_patches.json');
function assembleResearchRuntime(runtime){
 runtime=runtime.replace(/\r\n?/g,'\n');
 for(const {marker,product,research,research_file}of patches){
  const target=marker+'\n'+product;
  if(runtime.split(target).length!==2)throw Error('HP research assembly point changed: '+marker);
  const inserted=research_file?fs.readFileSync(path.join(__dirname,research_file),'utf8'):research;
  runtime=runtime.replace(target,inserted);
 }
 return runtime;
}
module.exports={assembleResearchRuntime};

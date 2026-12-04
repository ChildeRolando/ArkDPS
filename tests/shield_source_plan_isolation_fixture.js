'use strict';
// Independent class/method input faults. The production resolver is allowed
// to fail normally; no ready flag, capability, callback or receipt is forged.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module'),vm=require('node:vm'),assert=require('node:assert/strict');
const filename=path.resolve(__dirname,'event_probe_shield_native_chain_fixture.js');
function run(kind='full_plan'){
 assert(['full_plan','helper'].includes(kind));
 const metadata=structuredClone(require('./fixtures/atomic/shield-native-chain-metadata.json'));
 const row=metadata.classes.find(row=>row.key===(kind==='full_plan'?'ActionUtil':'Context'));
 const method=row.methods.find(row=>row.name===(kind==='full_plan'?'RunActions':'TakeSnapshot')&&row.argc===(kind==='full_plan'?4:0));assert(method);method.rva++;
 let source=fs.readFileSync(filename,'utf8');
 const anchor='machinery=machinery.replace(old,"const oracle=require(\'./fixtures/atomic/shield-native-chain-metadata.json\');");';
 assert.equal(source.split(anchor).length,2);
 source=source.replace(anchor,'machinery=machinery.replace(old,'+JSON.stringify('const oracle='+JSON.stringify(metadata)+';')+');');
 const compile='const loaded=new Module(traceFile,module);';assert.equal(source.split(compile).length,2);
 // The old fixture's explicit post-init retry was for intermediate producer
 // development. Skipping that fixture retry exposes the real startup failure;
 // the runtime's metadata lookup and failure path remain unchanged.
 const needle="const begin=source.indexOf('const runtime=')";
 const injection='source=source.replace('+JSON.stringify("if(main&&newFlag&&platform==='native_pc'){")+','+JSON.stringify("if(false&&main&&newFlag&&platform==='native_pc'){")+');'+needle;
 source=source.replace(compile,'machinery=machinery.replace('+JSON.stringify(needle)+','+JSON.stringify(injection)+');\n'+compile);
 const loaded=new Module(filename,module);loaded.filename=filename;loaded.paths=module.paths;loaded._compile(source,filename);
 let observed;
 const result=loaded.exports.run('mixed',{owned:true,afterCall({f}){observed=vm.runInContext('({source_ready:atomicSourceReferenceClasses!==null,money_plan:atomicShieldTotalMethods!==null,money_ready:atomicShieldTotalReady,chain_ready:atomicShieldChainReady})',f.context);}});
 result.isolation={kind,...observed};return result;
}
module.exports={run};
if(require.main===module)process.stdout.write(JSON.stringify(run(process.argv[2])));

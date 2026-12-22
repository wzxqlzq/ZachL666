const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8');
const elems=Object.fromEntries(Array.from(html.matchAll(/ id="([^"]+)"/g),m=>[m[1],{innerHTML:'',value:m[1]==='month'?119:''}]));
const get=id=>elems[id],ctx={document:{getElementById:get}};
try{
vm.runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1],ctx,{filename:'positive.js'});
const d=vm.runInNewContext('D',ctx);
let n=0;
for(const k of Object.keys(d.names))for(const m of Object.keys(d.public))for(const h of Object.keys(d.method)){
get('pick').value=k;get('mode').value=m;get('method').value=h;get('mode').onchange();
get('month').value=n%120;get('month').oninput();
for(const id of ['cards','parts','compare','windows','chart','readout','annual','sensitivity']){
const s=get(id).innerHTML;
assert.ok(s.length>0&&!/NaN|undefined|Infinity|null/.test(s),id)}
assert.equal(get('annual').innerHTML.match(/<tr/g).length,11);
assert.equal(get('compare').innerHTML.match(/<tr/g).length,23);
assert.ok(get('explain').innerHTML.includes(d.names[k]));
n++}
assert.equal(n,264);console.log(n,'view states passed')
}catch(e){console.error(e.message,e.stack.split('\n').filter(x=>x.length<160).slice(-7));process.exit(1)}

/* Check the offline report bindings without depending on a browser download. */
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const html = fs.readFileSync(process.argv[2],"utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const elements = Object.fromEntries(Array.from(html.matchAll(/ id="([^"]+)"/g), m => [m[1],{innerHTML:"",value:""}]));
const node = k => elements[k];
const ctx = {document:{getElementById:node}};
try {
  vm.runInNewContext(script,ctx,{filename:"phase.js"});
  const groups = vm.runInNewContext("D",ctx);
  let count = 0;
  for (const policy of Object.keys(groups.titles)) {
    for (const s of Object.keys(groups.cases)) {
      for (const h of Object.keys(groups.methods)) {
        node("pick").value=policy;
        node("scene").value=s;
        node("method").value=h;
        node("method").onchange();
        for (const id of ["tiles","earn","bars","key","rolling","windows","pieces","extra","ranks"]) {
          const content=node(id).innerHTML;
          assert.ok(content.length > 0 && !/undefined|NaN|Infinity|null/.test(content),id);
        }
        assert.equal(node("bars").innerHTML.match(/<title>/g).length,20);
        assert.equal(node("windows").innerHTML.match(/<tr/g).length,9);
        assert.equal(node("ranks").innerHTML.match(/<tr/g).length,13);
        assert.ok(node("key").innerHTML.includes(groups.titles[policy]));
        assert.ok(node("extra").innerHTML.includes((groups.more["reinvest|carry|"+h+"|all"][1]*100).toFixed(2)+"%"));
        count++;
      }
    }
  }
  assert.equal(count,108);
  console.log(count,"view states passed");
} catch(err) {
  console.error(String(err),err.stack.split("\n").filter(x=>x.length<220).slice(-5));
  process.exit(1);
}

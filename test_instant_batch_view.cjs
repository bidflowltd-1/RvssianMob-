const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const code=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
const sent=[],notices=[],nodes={};
const e={instantData:{demo:{armed:true,account:'Demo:42',count:3,batch_markets:{BTCUSDm:{id:'first',phase:'managing'},XAUUSDm:{id:'second',phase:'awaiting_approval'}}}},
 instantPending:false,instantGeneration:0,instantCurrent:true,expectedAccount:{account:42,server:'Demo'},
 location:{hostname:'localhost'},instantControlReady:()=>true,confirm:()=>true,drawInstantMode(){},
 api:async(route,body)=>sent.push([route,JSON.parse(JSON.stringify(body))]),notice:s=>notices.push(s),pollInstant:async()=>{},
 instantPanel:{querySelector(id){return nodes[id]??=( {} )}}};
vm.runInNewContext(code.slice(code.indexOf('async function instantBatchAction('),code.indexOf("instantPanel.querySelector('#instantDemo').onclick=")),e);
(async()=>{
 nodes['#batchBTCUSDm']={value:'10'};
 nodes['#batchXAUUSDm']={value:'5'};
 await nodes['#approveBTCUSDm'].onclick();assert.equal(sent.length,0);
 e.instantData.demo.batch_markets.BTCUSDm.phase='awaiting_approval';
 e.instantCurrent=false;await nodes['#approveBTCUSDm'].onclick();assert.equal(sent.length,0);
 e.instantCurrent=true;e.location.hostname='remote';await nodes['#approveBTCUSDm'].onclick();assert.equal(sent.length,0);
 e.location.hostname='host.example.ts.net';e.aurumPrivateControls=true;e.confirm=()=>false;await nodes['#approveBTCUSDm'].onclick();assert.equal(sent.length,0);
 e.confirm=()=>true;await nodes['#approveBTCUSDm'].onclick();assert.deepEqual(sent[0],['instant-next-batch',{account:'Demo:42',approval:'first',batches:10,confirm:'DEMO'}]);
 await nodes['#approveXAUUSDm'].onclick();assert.deepEqual(sent[1],['instant-next-batch',{account:'Demo:42',approval:'second',batches:5,confirm:'DEMO'}]);
 await nodes['#instantEndSession'].onclick();assert.deepEqual(sent[2],['instant-demo',{armed:false}]);
 console.log('Batch approval requires current authorized account, closed batch and explicit confirmation');
})().catch(err=>{console.error(err);process.exitCode=1});

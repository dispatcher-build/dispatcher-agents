const savedRecords=__RECORDS__
const offline=async()=>{throw new Error('Preview only. Open the worker in Dispatcher to run or download.')}
window.dispatcher={
  records:async({kind,limit=20}={})=>savedRecords.filter(r=>!kind||r.kind===kind).slice(0,limit),
  status:async()=>({status:'exited',running:false}),
  ready:async()=>true,outputs:async()=>[],uploads:async()=>[],chat:async()=>[],readUpload:async()=>null,
  run:offline,command:offline,upload:offline,download:offline,removeUpload:offline,query:offline
}
const previewBase=new URL(document.baseURI)
const previewOrigin=previewBase.protocol==='file:'?'null':previewBase.origin
window.addEventListener('message',e=>{
 if(e.source!==parent||e.origin!==previewOrigin||!['light','dark'].includes(e.data?.appearance))return
 const root=document.documentElement
 root.dataset.theme=e.data.appearance
 root.style.colorScheme=e.data.appearance
})

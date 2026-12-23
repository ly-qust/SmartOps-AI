// 不打印异常消息、请求头、页面内容或原始堆栈。仅接受已知脚本文件名和行号。
const name=require('node:path').basename(process.argv[1]||'')
function fail(error){
  let line='?'
  try{
    const frame=String(error.stack).split('\n').find(s=>s.trimStart().startsWith('at ')&&s.includes(name+':'))
    line=frame?.match(/\.cjs:(\d+):\d+/)?.[1]||'?'
  }catch{}
  const script=/^[a-z-]+\.cjs$/.test(name)?name:'browser'
  require('node:fs').writeSync(2,'Web check failed '+script+':'+line+'\n')
  process.exit(1)
}
process.on('uncaughtException',fail)
process.on('unhandledRejection',fail)
module.exports=fail

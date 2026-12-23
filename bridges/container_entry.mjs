// Runs inside the container. It offers the worker's proxy on a local port, since tools
// expect one, and then starts the tool. It decides nothing: the worker's side does.
import net from 'node:net'
import {spawn} from 'node:child_process'

const [socket,program,...args]=process.argv.slice(2)
const server=net.createServer({allowHalfOpen:true},client=>{
 const proxy=net.connect({path:socket,allowHalfOpen:true})
 client.pipe(proxy).pipe(client)
 client.on('error',()=>proxy.destroy())
 proxy.on('error',()=>client.destroy())
})
server.listen(3128,'127.0.0.1',()=>{
 const url='http://127.0.0.1:3128'
 const child=spawn(program,args,{stdio:'inherit',env:{...process.env,
  HTTPS_PROXY:url,https_proxy:url,HTTP_PROXY:url,http_proxy:url,NO_PROXY:'',no_proxy:''}})
 for(const name of ['SIGTERM','SIGINT'])process.on(name,()=>child.kill(name))
 child.on('error',error=>{console.error(error.message);process.exit(127)})
 child.on('exit',code=>process.exit(code??1))
})

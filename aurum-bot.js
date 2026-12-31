/* Aurum sentinel: display-only 3D status for the trading workspace.
   Reads dashboard state. Never arms, sizes, or sends orders. */
globalThis.AurumBot=(()=>{
  'use strict';
  const LABELS={
    idle:'Idle',watching:'Watching',live:'Orders armed',trading:'In a trade',
    paused:'Paused',error:'Error'
  };
  const AURUM=new Set(['Aurum Main','Aurum Scalp','Aurum Instant Scalp']);
  function resolve(input={}){
    const positions=Array.isArray(input.positions)?input.positions:[];
    const open=positions.filter(p=>AURUM.has(p.source)).length+(input.instantOpen||0);
    const pending=positions.filter(p=>p.pending).length+(input.pendingOrders||0);
    const enginesOn=Boolean(input.armed||input.scalpDemo||input.instantArmed||input.memberPaper);
    const liveOrders=Boolean((input.armed&&input.live)||input.scalpDemo||input.instantArmed);
    if(input.unreachable||input.statusError||input.connection==='Unreachable')
      return pack('error',input.statusError||'Dashboard unreachable',open,input);
    if(input.connection&&!['connected','—','Unreachable'].includes(input.connection))
      return pack(enginesOn||liveOrders?'error':'idle',input.lastError||'Waiting for MT5',open,input);
    if(input.lastError&&enginesOn)
      return pack('error',input.lastError,open,input);
    if(input.feedError&&(enginesOn||liveOrders))
      return pack('error',input.feedError,open,input);
    if(open>0)return pack('trading',open===1?'Holding 1 Aurum position':'Holding '+open+' Aurum positions',open,input);
    if(liveOrders)return pack('live',input.armed&&input.live&&input.accountType==='real'?'Live orders armed':input.hubDemo||input.scalpDemo||input.instantArmed||input.accountType==='demo'?'Demo entries armed':'MT5 orders armed',open,input);
    if(input.armed||input.memberPaper)return pack('watching',input.memberPaper&&!input.armed?'Member paper · watching setups':'Paper mode · watching setups',open,input);
    if(input.connected||input.connection==='connected')
      return pack('paused',pending?'Disarmed · pending orders remain':'Disarmed · waiting to start',open,input);
    return pack('idle','Waiting for the trading host',open,input);
  }
  function learningOf(input){
    const status=input.trainingStatus||input.training?.status||'';
    const message=input.trainingMessage||input.training?.message||'';
    if(status==='running')return true;
    if(status==='queued'&&message&&!/when MT5 connects/i.test(message))return true;
    return Boolean(input.learning);
  }
  function pack(state,detail,open,input={}){
    const learning=learningOf(input);
    const message=input.trainingMessage||input.training?.message||'';
    return {
      state,open,learning,learningMessage:learning?message:'',
      label:LABELS[state]+(learning?' · Learning':''),
      detail:learning?detail+' · '+(message||'Models are training'):detail
    };
  }

  const reduced=()=>globalThis.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
  const hosts=new Map();
  let gl,prog,buf,idx,glCanvas,raf=0,lastState='idle',lastLearning=false,burstUntil=0,openCount=0,ready=false,failed=false;
  const u={};

  function mat4(){return new Float32Array(16);}
  function ident(m){m.set([1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]);return m;}
  function mul(a,b,o=mat4()){
    for(let c=0;c<4;c++)for(let r=0;r<4;r++)
      o[c*4+r]=a[r]*b[c*4]+a[4+r]*b[c*4+1]+a[8+r]*b[c*4+2]+a[12+r]*b[c*4+3];
    return o;
  }
  function persp(fovy,aspect,near,far){
    const f=1/Math.tan(fovy/2),m=mat4();
    m[0]=f/aspect;m[5]=f;m[10]=(far+near)/(near-far);m[11]=-1;m[14]=2*far*near/(near-far);return m;
  }
  function lookAt(eye,target,up){
    const z=norm(sub(eye,target)),x=norm(cross(up,z)),y=cross(z,x),m=ident(mat4());
    m[0]=x[0];m[1]=y[0];m[2]=z[0];m[4]=x[1];m[5]=y[1];m[6]=z[1];m[8]=x[2];m[9]=y[2];m[10]=z[2];
    m[12]=-dot(x,eye);m[13]=-dot(y,eye);m[14]=-dot(z,eye);return m;
  }
  const sub=(a,b)=>[a[0]-b[0],a[1]-b[1],a[2]-b[2]];
  const dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
  const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
  function norm(v){const l=Math.hypot(v[0],v[1],v[2])||1;return [v[0]/l,v[1]/l,v[2]/l];}
  function trans(x,y,z){const m=ident(mat4());m[12]=x;m[13]=y;m[14]=z;return m;}
  function scale(x,y,z){const m=ident(mat4());m[0]=x;m[5]=y;m[10]=z;return m;}
  function rotY(a){const c=Math.cos(a),s=Math.sin(a),m=ident(mat4());m[0]=c;m[2]=-s;m[8]=s;m[10]=c;return m;}
  function rotX(a){const c=Math.cos(a),s=Math.sin(a),m=ident(mat4());m[5]=c;m[6]=s;m[9]=-s;m[10]=c;return m;}
  function rotZ(a){const c=Math.cos(a),s=Math.sin(a),m=ident(mat4());m[0]=c;m[1]=s;m[4]=-s;m[5]=c;return m;}
  function compose(...ms){return ms.reduce((a,b)=>mul(a,b));}

  function pushMesh(dst,verts,indices,base){
    const start=dst.v.length/8;
    for(const v of verts)dst.v.push(...v);
    for(const i of indices)dst.i.push(start+i);
  }
  function box(w,h,d){
    const x=w/2,y=h/2,z=d/2;
    const faces=[
      [[-x,-y,z],[x,-y,z],[x,y,z],[-x,y,z],[0,0,1]],
      [[x,-y,-z],[-x,-y,-z],[-x,y,-z],[x,y,-z],[0,0,-1]],
      [[-x,y,z],[x,y,z],[x,y,-z],[-x,y,-z],[0,1,0]],
      [[-x,-y,-z],[x,-y,-z],[x,-y,z],[-x,-y,z],[0,-1,0]],
      [[x,-y,z],[x,-y,-z],[x,y,-z],[x,y,z],[1,0,0]],
      [[-x,-y,-z],[-x,-y,z],[-x,y,z],[-x,y,-z],[-1,0,0]]
    ];
    const verts=[],indices=[];
    faces.forEach((f,fi)=>{
      const n=f[4];
      for(let i=0;i<4;i++)verts.push([f[i][0],f[i][1],f[i][2],n[0],n[1],n[2],0,0]);
      const o=fi*4;indices.push(o,o+1,o+2,o,o+2,o+3);
    });
    return {verts,indices};
  }
  function cylinder(r,h,seg=18,hex=false){
    const verts=[],indices=[],n=hex?6:seg,hh=h/2;
    for(let i=0;i<=n;i++){
      const a=i/n*Math.PI*2+(hex?Math.PI/6:0),c=Math.cos(a),s=Math.sin(a);
      verts.push([c*r,-hh,s*r,c,0,s,0,0],[c*r,hh,s*r,c,0,s,0,0]);
    }
    for(let i=0;i<n;i++){const o=i*2;indices.push(o,o+1,o+2,o+1,o+3,o+2);}
    const top=verts.length,bot=top+1;
    verts.push([0,hh,0,0,1,0,0,0],[0,-hh,0,0,-1,0,0,0]);
    for(let i=0;i<n;i++){
      const a=i/n*Math.PI*2+(hex?Math.PI/6:0),b=((i+1)%n)/n*Math.PI*2+(hex?Math.PI/6:0);
      const t=verts.length;
      verts.push([Math.cos(a)*r,hh,Math.sin(a)*r,0,1,0,0,0],[Math.cos(b)*r,hh,Math.sin(b)*r,0,1,0,0,0]);
      indices.push(top,t,t+1);
      const u0=verts.length;
      verts.push([Math.cos(a)*r,-hh,Math.sin(a)*r,0,-1,0,0,0],[Math.cos(b)*r,-hh,Math.sin(b)*r,0,-1,0,0,0]);
      indices.push(bot,u0+1,u0);
    }
    return {verts,indices};
  }
  function sphere(r,seg=12){
    const verts=[],indices=[];
    for(let y=0;y<=seg;y++){
      const v=y/seg,phi=v*Math.PI;
      for(let x=0;x<=seg;x++){
        const u=x/seg,th=u*Math.PI*2,nx=Math.sin(phi)*Math.cos(th),ny=Math.cos(phi),nz=Math.sin(phi)*Math.sin(th);
        verts.push([nx*r,ny*r,nz*r,nx,ny,nz,u,v]);
      }
    }
    for(let y=0;y<seg;y++)for(let x=0;x<seg;x++){
      const a=y*(seg+1)+x,b=a+seg+1;indices.push(a,b,a+1,b,b+1,a+1);
    }
    return {verts,indices};
  }
  function torus(R,r,n=28,m=10){
    const verts=[],indices=[];
    for(let i=0;i<=n;i++){
      const u=i/n*Math.PI*2,cu=Math.cos(u),su=Math.sin(u);
      for(let j=0;j<=m;j++){
        const v=j/m*Math.PI*2,cv=Math.cos(v),sv=Math.sin(v);
        const nx=cu*cv,ny=sv,nz=su*cv;
        verts.push([(R+r*cv)*cu,r*sv,(R+r*cv)*su,nx,ny,nz,i/n,j/m]);
      }
    }
    for(let i=0;i<n;i++)for(let j=0;j<m;j++){
      const a=i*(m+1)+j,b=a+m+1;indices.push(a,b,a+1,b,b+1,a+1);
    }
    return {verts,indices};
  }

  const MESH={};
  function mesh(name,built){
    const verts=new Float32Array(built.verts.flat()),indices=new Uint16Array(built.indices);
    const vbo=gl.createBuffer(),ibo=gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER,vbo);gl.bufferData(gl.ARRAY_BUFFER,verts,gl.STATIC_DRAW);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,ibo);gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,indices,gl.STATIC_DRAW);
    MESH[name]={vbo,ibo,count:indices.length};
  }

  function compile(type,src){
    const s=gl.createShader(type);gl.shaderSource(s,src);gl.compileShader(s);
    if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s));
    return s;
  }
  function initGL(){
    if(ready||failed)return ready;
    glCanvas=document.createElement('canvas');
    gl=glCanvas.getContext('webgl',{alpha:true,antialias:true,premultipliedAlpha:false,preserveDrawingBuffer:true});
    if(!gl){failed=true;return false;}
    const vs=`attribute vec3 aPos;attribute vec3 aNrm;uniform mat4 uMVP;uniform mat4 uModel;
      varying vec3 vN;varying vec3 vW;void main(){vec4 w=uModel*vec4(aPos,1.0);vW=w.xyz;
      vN=mat3(uModel)*aNrm;gl_Position=uMVP*vec4(aPos,1.0);}`;
    const fs=`precision mediump float;varying vec3 vN;varying vec3 vW;
      uniform vec3 uColor;uniform vec3 uEye;uniform float uMetal;uniform float uEmit;uniform float uAlpha;
      void main(){vec3 n=normalize(vN);vec3 l=normalize(vec3(.45,.85,.55));vec3 v=normalize(uEye-vW);
      vec3 h=normalize(l+v);float nd=max(dot(n,l),0.0);float sp=pow(max(dot(n,h),0.0),mix(18.0,64.0,uMetal));
      float rim=pow(1.0-max(dot(n,v),0.0),2.2);vec3 col=uColor*(.22+nd*.78)+vec3(1.0,.93,.72)*sp*(.18+.7*uMetal)
        +uColor*rim*.35+uColor*uEmit;gl_FragColor=vec4(col,uAlpha);}`;
    try{
      prog=gl.createProgram();
      gl.attachShader(prog,compile(gl.VERTEX_SHADER,vs));
      gl.attachShader(prog,compile(gl.FRAGMENT_SHADER,fs));
      gl.linkProgram(prog);
      if(!gl.getProgramParameter(prog,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(prog));
    }catch{failed=true;return false;}
    gl.useProgram(prog);
    u.mvp=gl.getUniformLocation(prog,'uMVP');u.model=gl.getUniformLocation(prog,'uModel');
    u.color=gl.getUniformLocation(prog,'uColor');u.eye=gl.getUniformLocation(prog,'uEye');
    u.metal=gl.getUniformLocation(prog,'uMetal');u.emit=gl.getUniformLocation(prog,'uEmit');
    u.alpha=gl.getUniformLocation(prog,'uAlpha');
    u.pos=gl.getAttribLocation(prog,'aPos');u.nrm=gl.getAttribLocation(prog,'aNrm');
    mesh('box',box(1,1,1));mesh('hex',cylinder(1,1,6,true));mesh('cyl',cylinder(1,1,16));
    mesh('sph',sphere(1,14));mesh('ring',torus(.72,.045,32,8));mesh('halo',torus(.92,.018,36,6));
    gl.enable(gl.DEPTH_TEST);gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);
    ready=true;return true;
  }

  function drawMesh(name,model,vp,color,metal,emit,alpha,eye){
    const m=MESH[name];
    gl.bindBuffer(gl.ARRAY_BUFFER,m.vbo);gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,m.ibo);
    gl.vertexAttribPointer(u.pos,3,gl.FLOAT,false,32,0);gl.vertexAttribPointer(u.nrm,3,gl.FLOAT,false,32,12);
    gl.uniformMatrix4fv(u.model,false,model);gl.uniformMatrix4fv(u.mvp,false,mul(vp,model));
    gl.uniform3fv(u.color,color);gl.uniform3fv(u.eye,eye);gl.uniform1f(u.metal,metal);
    gl.uniform1f(u.emit,emit);gl.uniform1f(u.alpha,alpha);
    gl.drawElements(gl.TRIANGLES,m.count,gl.UNSIGNED_SHORT,0);
  }

  const GOLD=[.93,.76,.42],GOLD2=[.78,.58,.24],DARK=[.10,.13,.18],INK=[.06,.08,.11],
        GREEN=[.36,.87,.71],RED=[1,.57,.55],MUTED=[.42,.48,.58],
        BRAIN=[.42,.78,.98],BRAIN2=[.62,.52,.98],CORE=[.95,.97,1],SPARK=[.55,.92,.86];

  function palette(state){
    if(state==='error')return {visor:RED,gem:RED,ring:RED,emit:.55};
    if(state==='trading')return {visor:[.25,.95,.72],gem:GREEN,ring:GREEN,emit:.7};
    if(state==='live')return {visor:[1,.86,.45],gem:GREEN,ring:GOLD,emit:.62};
    if(state==='watching')return {visor:GOLD,gem:GOLD,ring:GOLD2,emit:.28};
    if(state==='paused')return {visor:MUTED,gem:MUTED,ring:MUTED,emit:.08};
    return {visor:[.55,.48,.28],gem:GOLD2,ring:GOLD2,emit:.16};
  }

  function renderBot(state,t,burst,learning){
    const w=glCanvas.width,h=glCanvas.height;
    gl.viewport(0,0,w,h);gl.clearColor(0,0,0,0);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    const eye=[0,1.18,3.35],proj=persp(Math.PI/5.2,w/h,.1,20),view=lookAt(eye,[0,.78,0],[0,1,0]),vp=mul(proj,view);
    gl.useProgram(prog);gl.enableVertexAttribArray(u.pos);gl.enableVertexAttribArray(u.nrm);
    const pal=palette(state),motion=!reduced();
    const bob=motion?(state==='idle'||state==='paused'?.018:state==='trading'?.01:.03)*Math.sin(t*(state==='live'?3.2:1.6)):0;
    const yaw=motion?(state==='live'?.18*Math.sin(t*.7):state==='watching'?.1*Math.sin(t*.45):state==='error'?.04*Math.sin(t*8):learning?.06*Math.sin(t*.9):0):0;
    const tilt=state==='paused'?.08:state==='error'?.05:0;
    const root=compose(trans(0,bob,0),rotY(yaw),rotX(tilt));
    const spin=motion?(state==='live'?t*1.8:state==='watching'?t*.9:state==='trading'?t*.35:state==='idle'?t*.22:0):0;
    const scan=motion&&(state==='live'||state==='watching')?.16*Math.sin(t*(state==='live'?4.4:2.2)):0;
    const pulse=motion&&(state==='live'||burst)?(.12+.1*Math.sin(t*6)):0;
    const think=learning?(motion?.5+.5*Math.sin(t*5.4):.72):0;

    drawMesh('cyl',compose(root,trans(0,.04,0),scale(1.05,.05,1.05)),vp,INK,.2,0,1,eye);
    drawMesh('hex',compose(root,trans(0,.1,0),scale(.78,.08,.78)),vp,GOLD2,.85,.04,1,eye);
    drawMesh('hex',compose(root,trans(0,.42,0),scale(.46,.52,.38)),vp,DARK,.35,0,1,eye);
    drawMesh('hex',compose(root,trans(0,.42,.2),scale(.28,.28,.04)),vp,GOLD,.9,.08+pulse,1,eye);
    drawMesh('box',compose(root,trans(-.055,.43,.235),rotZ(.42),scale(.028,.2,.018)),vp,INK,.15,0,1,eye);
    drawMesh('box',compose(root,trans(.055,.43,.235),rotZ(-.42),scale(.028,.2,.018)),vp,INK,.15,0,1,eye);
    drawMesh('box',compose(root,trans(0,.41,.236),scale(.09,.024,.016)),vp,INK,.15,0,1,eye);
    drawMesh('sph',compose(root,trans(-.52,.62,0),scale(.1,.1,.1)),vp,GOLD,.8,.05,1,eye);
    drawMesh('sph',compose(root,trans(.52,.62,0),scale(.1,.1,.1)),vp,GOLD,.8,.05,1,eye);
    drawMesh('cyl',compose(root,trans(-.58,.4,0),rotZ(.35),scale(.045,.22,.045)),vp,GOLD2,.7,.02,1,eye);
    drawMesh('cyl',compose(root,trans(.58,.4,0),rotZ(-.35),scale(.045,.22,.045)),vp,GOLD2,.7,.02,1,eye);
    if(learning){
      const lobe=.175+think*.022;
      drawMesh('sph',compose(root,trans(-.1,1.06,.06),scale(lobe,lobe*.88,lobe*.9)),vp,BRAIN,.16,.5+think*.45,.98,eye);
      drawMesh('sph',compose(root,trans(.1,1.06,.06),scale(lobe,lobe*.88,lobe*.9)),vp,BRAIN2,.16,.46+think*.4,.98,eye);
      drawMesh('sph',compose(root,trans(0,1.08,.12),scale(.072+think*.018,.066+think*.016,.068)),vp,CORE,.08,.82+think*.2,1,eye);
      for(let i=0;i<7;i++){
        const a=(motion?t*1.7:0)+i*Math.PI*2/7;
        const fold=.032+((i%2)?think*.01:0);
        drawMesh('sph',compose(root,trans(Math.cos(a)*.14,1.06+Math.sin(a*2)*.04,.05+Math.sin(a)*.08),scale(fold,fold,fold)),vp,i%2?SPARK:CORE,.12,.75+think*.25,.94,eye);
      }
    }
    drawMesh('hex',compose(root,trans(0,.98,0),scale(.4,.34,.36)),vp,GOLD,.78,.06+pulse*.4+(learning?.12+think*.18:0),learning?.28:1,eye);
    drawMesh('box',compose(root,trans(0,.98,.3),scale(.5,.16,.06)),vp,INK,.15,0,1,eye);
    drawMesh('box',compose(root,trans(scan,.98,.335),scale(.16,.045,.02)),vp,learning?CORE:pal.visor,.2,(learning?.55+think*.3:pal.emit+.25),1,eye);
    drawMesh('cyl',compose(root,trans(0,1.28,0),scale(.035,.18,.035)),vp,GOLD2,.7,learning?.2+think*.2:0,1,eye);
    drawMesh('sph',compose(root,trans(0,1.42,0),scale(.07+think*.02,.07+think*.02,.07+think*.02)),vp,learning?CORE:pal.gem,.4,pal.emit+.3+think*.45,1,eye);
    if(learning){
      const orbit=motion?t:0;
      for(let i=0;i<6;i++){
        const a=orbit*(1.55+i*.08)+i*Math.PI/3;
        const y=1.02+Math.sin(a*2+orbit*.8)*.09;
        const node=.028+((i+Math.floor(orbit*3))%3===0?.012:0);
        drawMesh('sph',compose(root,trans(Math.cos(a)*.5,y,Math.sin(a)*.44),scale(node,node,node)),vp,i%2?CORE:SPARK,.1,.8+think*.2,.95,eye);
        const b=a+Math.PI/6, mid=.5+.08*Math.sin(orbit*4+i);
        drawMesh('sph',compose(root,trans(Math.cos(b)*mid,1.04+Math.sin(orbit*3+i)*.05,Math.sin(b)*mid),scale(.014,.014,.014)),vp,BRAIN,.05,.9,.8,eye);
      }
      drawMesh('halo',compose(root,trans(0,1.02,0),rotX(1.18),rotY(orbit*2.3),scale(1.18,1.18,1.18)),vp,BRAIN,.25,.4+think*.25,.72,eye);
      drawMesh('ring',compose(root,trans(0,1.06,0),rotX(.85),rotY(-orbit*2.8),scale(.88,.88,.88)),vp,SPARK,.35,.32+think*.2,.78,eye);
      drawMesh('halo',compose(root,trans(0,1.0,0),rotX(Math.PI/2),rotY(orbit*1.4),scale(1.28+think*.08,1.28+think*.08,1.28+think*.08)),vp,CORE,.2,.28+think*.2,.45,eye);
    }
    drawMesh('ring',compose(root,trans(0,.62,0),rotX(1.15),rotY(spin),scale(1.05,1.05,1.05)),vp,pal.ring,.75,.12+pulse, .92,eye);
    drawMesh('ring',compose(root,trans(0,.38,0),rotX(1.35),rotY(-spin*1.25),scale(.92,.92,.92)),vp,GOLD2,.7,.08,.8,eye);
    if(state==='live'||state==='watching')
      drawMesh('halo',compose(root,trans(0,.08,0),rotX(Math.PI/2),scale(1.15,1.15,1.15)),vp,pal.ring,.4,.2,.55,eye);
    if(burst){
      const k=Math.max(0,1-(burstUntil-performance.now())/900);
      drawMesh('halo',compose(root,trans(0,.5,0),rotX(Math.PI/2),scale(1+k*1.4,1+k*1.4,1+k*1.4)),vp,GOLD,.3,.6,Math.max(0,.7-k),eye);
    }
  }

  function paintFallback(canvas,state,learning){
    const ctx=canvas.getContext('2d');if(!ctx)return;
    const w=canvas.width,h=canvas.height;ctx.clearRect(0,0,w,h);
    const pal=palette(state),cx=w/2,cy=h*.56,s=Math.min(w,h);
    ctx.fillStyle='#1a2230';ctx.beginPath();ctx.ellipse(cx,cy+s*.28,s*.28,s*.06,0,0,Math.PI*2);ctx.fill();
    ctx.fillStyle='#c9a45a';ctx.beginPath();ctx.moveTo(cx,cy-s*.28);ctx.lineTo(cx+s*.18,cy-s*.08);ctx.lineTo(cx+s*.14,cy+s*.16);
    ctx.lineTo(cx-s*.14,cy+s*.16);ctx.lineTo(cx-s*.18,cy-s*.08);ctx.closePath();ctx.fill();
    if(learning){
      ctx.fillStyle='#7ec8ff';ctx.beginPath();ctx.arc(cx-s*.04,cy-s*.16,s*.055,0,Math.PI*2);ctx.fill();
      ctx.fillStyle='#b7a6ff';ctx.beginPath();ctx.arc(cx+s*.04,cy-s*.16,s*.055,0,Math.PI*2);ctx.fill();
      ctx.strokeStyle='#9be7dc';ctx.lineWidth=Math.max(1,s*.012);
      ctx.beginPath();ctx.arc(cx,cy-s*.16,s*.12,0,Math.PI*2);ctx.stroke();
    }
    ctx.fillStyle='#0c1016';ctx.fillRect(cx-s*.12,cy-s*.1,s*.24,s*.07);
    ctx.fillStyle=`rgb(${(learning?[.95,.97,1]:pal.visor).map(v=>Math.round(v*255)).join(',')})`;ctx.fillRect(cx-s*.05,cy-s*.085,s*.1,s*.04);
  }

  function sizeCanvas(canvas){
    const dpr=Math.min(globalThis.devicePixelRatio||1,1.5);
    const w=Math.max(2,Math.round(canvas.clientWidth*dpr)),h=Math.max(2,Math.round(canvas.clientHeight*dpr));
    if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
  }

  function visibleHosts(){
    return [...hosts.values()].filter(h=>h.canvas.isConnected&&h.canvas.getClientRects().length&&!document.hidden);
  }

  function frame(now){
    raf=0;
    const shown=visibleHosts();
    if(!shown.length)return;
    const t=now/1000,burst=now<burstUntil;
    const useGL=initGL();
    if(useGL){
      const dpr=Math.min(globalThis.devicePixelRatio||1,1.5);
      const side=Math.round(220*dpr);
      if(glCanvas.width!==side){glCanvas.width=side;glCanvas.height=side;}
      renderBot(lastState,reduced()?0:t,burst&&!reduced(),lastLearning);
    }
    for(const host of shown){
      sizeCanvas(host.canvas);
      const ctx=host.canvas.getContext('2d');
      if(!ctx)continue;
      ctx.clearRect(0,0,host.canvas.width,host.canvas.height);
      if(useGL)ctx.drawImage(glCanvas,0,0,host.canvas.width,host.canvas.height);
      else paintFallback(host.canvas,lastState,lastLearning);
    }
    if(!reduced()||burst)raf=requestAnimationFrame(frame);
  }
  function kick(){if(!raf)raf=requestAnimationFrame(frame);}

  function ensureHost(node){
    if(hosts.has(node))return hosts.get(node);
    const canvas=document.createElement('canvas');
    canvas.setAttribute('role','img');
    node.append(canvas);
    const host={node,canvas};hosts.set(node,host);return host;
  }

  function mount(root=document){
    for(const node of root.querySelectorAll('[data-bot-host]'))ensureHost(node);
    kick();
  }

  function sync(input){
    const resolved=resolve(input);
    if(resolved.open>openCount)burstUntil=performance.now()+900;
    openCount=resolved.open;
    lastState=resolved.state;
    lastLearning=Boolean(resolved.learning);
    const nodes=document.querySelectorAll('[data-bot-host]');
    for(const node of nodes){
      ensureHost(node);
      node.dataset.state=resolved.state;
      node.dataset.learning=String(lastLearning);
      const canvas=node.querySelector('canvas');
      if(canvas)canvas.setAttribute('aria-label','Aurum bot · '+resolved.label+'. '+resolved.detail);
    }
    for(const el of document.querySelectorAll('[data-bot-label]')){
      if(el.textContent!==resolved.label)el.textContent=resolved.label;
    }
    for(const el of document.querySelectorAll('[data-bot-detail]')){
      if(el.textContent!==resolved.detail)el.textContent=resolved.detail;
    }
    kick();
    return resolved;
  }

  if(typeof document!=='undefined'){
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)kick();});
    globalThis.addEventListener?.('resize',kick);
  }
  return {resolve,mount,sync,LABELS};
})();
if(typeof module!=='undefined')module.exports=globalThis.AurumBot;

"""Receiver-initiated sessions. Only the controller listens."""
import base64, hashlib, json, os, re, secrets, shutil, socket, ssl, threading, time
from collections import deque
from select import select
from wifi import local
from pathlib import Path, PureWindowsPath
from datetime import datetime, timezone, timedelta
from tempfile import TemporaryDirectory

CHUNK = 2**20
RENDER_TYPES=set('.png .jpg .jpeg .jpe .jp2 .j2c .bmp .tga .rgb .rgba .sgi .cin .dpx .exr .hdr .tif .tiff .webp .avif .jxl .iff .psd'.split())

def check_proxy(encoded,width,height):
    raw=base64.b64decode(encoded,validate=True)
    header=re.match(rb'P6\n([1-9]\d{0,2}) ([1-9]\d{0,2})\n255\n',raw)
    if not header:raise ValueError('Invalid preview')
    w,h=map(int,header.groups())
    if w>width or h>height or len(raw)!=header.end()+3*w*h:raise ValueError('Invalid preview dimensions')
    return raw

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for part in iter(lambda:stream.read(CHUNK), b''):
            h.update(part)
    return h.hexdigest()

def safe(root, name):
    if not isinstance(name,str) or not name or '\\' in name or ':' in name:
        raise ValueError('Invalid path')
    for part in name.split('/'):
        reserved=os.path.isreserved(part) if hasattr(os.path,'isreserved') else PureWindowsPath(part).is_reserved()
        if not part or part.endswith((' ','.')) or reserved or any(ord(c)<32 for c in part):
            raise ValueError('Unsafe filename')
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('Outside root')
    return path

def excluded(path):
    return (path.name.startswith('.') or bool(getattr(path.stat(),'st_file_attributes',0)&6)
            or path.suffix.lower() in {'.pem','.pfx','.p12','.key','.kdbx','.exe','.bat','.ps1','.cmd','.dll','.lnk','.blend1'}
            or path.name.lower() in {'credentials','id_rsa','id_ed25519','desktop.ini','thumbs.db'})

def blend_manifest(path):
    path=Path(path)
    if (path.suffix.lower()!='.blend' or excluded(path) or not path.is_file()
            or path.is_symlink() or getattr(path.lstat(),'st_file_attributes',0)&1024):
        raise ValueError('Select a regular .blend file')
    safe(path.parent,path.name)
    before=path.stat()
    return {path.name:[digest(path),before.st_size,before.st_mtime_ns]}

def scan(root, project=False):
    root = root.resolve()
    manifest = {}
    def fail(e): raise e
    for folder,dirs,files in os.walk(root,onerror=fail):
        if project:
            dirs[:] = [n for n in dirs if not excluded(Path(folder)/n)]
            files = [n for n in files if Path(n).suffix.lower()=='.blend' and not excluded(Path(folder)/n)]
        for name in dirs+files:
            path=Path(folder)/name
            if path.is_symlink() or getattr(path.lstat(),'st_file_attributes',0)&1024:
                raise ValueError('Links not supported: '+name)
        for name in files:
            path=Path(folder)/name
            key=path.relative_to(root).as_posix()
            safe(root,key)
            before=path.stat()
            manifest[key]=[digest(path),before.st_size,before.st_mtime_ns]
    return manifest

def certificate():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    key=ec.generate_private_key(ec.SECP256R1())
    subject=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'Render Queue')])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
          .public_key(key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now-timedelta(minutes=2)).not_valid_after(now+timedelta(days=365))
          .sign(key,hashes.SHA256()))
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with TemporaryDirectory() as tmp:
        file=Path(tmp)/'tls.pem'
        file.write_bytes(key.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.PKCS8,ser.NoEncryption())+cert.public_bytes(ser.Encoding.PEM))
        ctx.load_cert_chain(file)
    return ctx,cert.fingerprint(hashes.SHA256()).hex()

PORT=47921
PAIR_SECONDS=600

def configure_tls(ctx):
    # Python ssl exposes tls-unique for TLS 1.2, not tls-exporter for TLS 1.3.
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers('ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-ECDSA-AES128-GCM-SHA256')
    ctx.options |= ssl.OP_NO_TICKET | ssl.OP_NO_RENEGOTIATION

def pairing_code(conn):
    # Short authentication string for manual comparison, never sent on the wire.
    binding=conn.get_channel_binding('tls-unique')
    if not binding or conn.session_reused:raise PermissionError('Fresh TLS session required')
    tag=hashlib.sha256(b'RenderStride 1.9 pairing\0'+binding).digest()
    return f"{int.from_bytes(tag,'big')%100000000:08d}"

def send_packet(conn,data):
    if not 0<len(data)<=16*CHUNK:raise ValueError('Invalid message size')
    conn.sendall(len(data).to_bytes(4,'big')+data)

def receive(conn,limit=16*CHUNK):
    def read(n):
        buf=bytearray()
        while len(buf)<n:
            part=conn.recv(min(65536,n-len(buf)))
            if not part:raise ConnectionError('Disconnected')
            buf.extend(part)
        return bytes(buf)
    size=int.from_bytes(read(4),'big')
    if not 0<size<=limit:raise ValueError('Invalid message size')
    return read(size)

def interrupt(conn):
    if conn is None:return
    # Wake recv without releasing the Windows handle while TLS still uses it.
    try:socket.socket.shutdown(conn,socket.SHUT_RDWR)
    except OSError:pass

class Controller:
    def __init__(self,ip,port=PORT):
        if not (local(ip) or ip=='127.0.0.1'):raise ValueError('Private network only')
        self.ctx,_=certificate()
        configure_tls(self.ctx)
        self.lock=threading.Lock()
        self.connections={}
        self.pending={}
        self.closed=False
        self.listener=socket.create_server((ip,port),backlog=16)
        self.address=self.listener.getsockname()
        self.listener.settimeout(.15)
        self.thread=threading.Thread(target=self.accept,daemon=True)
        self.thread.start()

    def accept(self):
        arrivals=deque()
        while not self.closed:
            try:raw,(ip,_)=self.listener.accept()
            except TimeoutError:continue
            except OSError:return
            now=time.monotonic()
            while arrivals and now-arrivals[0]>10:arrivals.popleft()
            with self.lock:
                if self.closed or not (local(ip) or ip=='127.0.0.1') or len(arrivals)>=32 or len(self.connections)>=40:
                    raw.close()
                    continue
                arrivals.append(now)
                raw.settimeout(6)
                try:conn=self.ctx.wrap_socket(raw,server_side=True,do_handshake_on_connect=False)
                except OSError:
                    raw.close()
                    continue
                guard=self.connections[conn]=threading.RLock()
            threading.Thread(target=self.register,args=(conn,ip,guard),daemon=True).start()

    def register(self,conn,ip,guard):
        try:
            with guard:
                if self.closed:return
                conn.do_handshake()
                hello=receive(conn,160).decode('utf8')
            name=hello.removeprefix('RS19|')
            if not hello.startswith('RS19|') or not name.strip() or len(name)>32 or not name.isprintable():
                raise ValueError('Invalid receiver')
            client=Client(self,conn,ip,name,guard)
            with self.lock:
                if self.closed or len(self.pending)>=12:raise ConnectionError('Busy')
                self.pending[client.address]=client
        except (OSError,ValueError):
            self.drop(conn)

    def drop(self,conn):
        with self.lock:guard=self.connections.pop(conn,None)
        if guard is None:return
        interrupt(conn)
        def finish():
            with guard:conn.close()
        if guard.acquire(False):
            try:conn.close()
            finally:guard.release()
        else:threading.Thread(target=finish,daemon=True).start()

    def requests(self):
        with self.lock:items=list(self.pending.values())
        for c in items:
            if not c.lock.acquire(False):continue
            try:
                if not c.closed and not c.paired and (time.monotonic()>=c.expires or select([c.conn],[],[],0)[0]):
                    c.close()
            except (ValueError,OSError):c.close()
            finally:c.lock.release()
        return [c for c in items if not c.closed]

    def close(self):
        with self.lock:
            self.closed=True
            self.pending.clear()
            sockets=list(self.connections)
        self.thread.join()
        self.listener.close()
        for conn in sockets:self.drop(conn)

class Worker:
    def __init__(self,controller,cache,shared,submit,*,approve,name):
        if not (local(controller[0]) or controller[0]=='127.0.0.1'):raise ValueError('Private network only')
        self.controller=controller
        self.public_name=name
        self.approve=approve
        self.bound_peer=None
        self.session_id=secrets.token_hex(16)
        self.cache=Path(cache).resolve()
        self.blobs=self.cache/'files'/self.session_id
        self.shared=Path(shared).resolve() if shared else None
        self.submit=submit
        self.lock=threading.Lock()
        self.remaining=20*1024**3
        self.closed=False
        self.code=''
        self.error=''
        self.conn=None
        self.cache.mkdir(parents=True,exist_ok=True)
        threading.Thread(target=self.run,daemon=True).start()

    def run(self):
        try:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname=False
            ctx.verify_mode=ssl.CERT_NONE
            configure_tls(ctx)
            with socket.create_connection(self.controller,8) as raw:
                with ctx.wrap_socket(raw) as conn:
                    self.conn=conn
                    if self.closed:return
                    send_packet(conn,('RS19|'+self.public_name).encode())
                    self.expires=time.monotonic()+PAIR_SECONDS
                    self.code=pairing_code(conn)
                    conn.settimeout(PAIR_SECONDS)
                    if receive(conn,16)!=b'pair':raise PermissionError('Pairing declined')
                    if time.monotonic()>=self.expires or self.closed:return
                    if not self.approve(self.controller[0]) or self.closed or time.monotonic()>=self.expires:
                        raise PermissionError('Pairing declined')
                    self.bound_peer=(self.controller[0],self.session_id)
                    self.code=''
                    conn.settimeout(90)
                    send_packet(conn,b'approved')
                    while not self.closed:
                        packet=receive(conn)
                        header,_,body=packet.partition(b'\n')
                        try:
                            value=self.process(json.loads(header),body)
                            response=json.dumps({'value':value}).encode()
                        except Exception as exc:response=json.dumps({'error':str(exc)[:1024]}).encode()
                        send_packet(conn,response)
        except (OSError,ValueError) as exc:
            if not self.closed:
                self.error='已中斷連線' if self.bound_peer else '配對逾時，請重新申請' if self.code and isinstance(exc,TimeoutError) else '配對已取消，請重新申請' if self.code else '無法加入，請確認主控已啟用及 IP 正確'
        finally:
            self.closed=True
            self.code=''

    def close(self):
        self.closed=True
        self.code=''
        interrupt(self.conn)

    def process(self,req,body):
        if self.closed or not self.bound_peer:raise PermissionError('Disconnected')
        op=req['op']
        if op=='log':
            path=Path(self.submit(dict(action='log_path',id=req['id'])))
            with path.open('rb') as stream:
                stream.seek(max(0,path.stat().st_size-64000))
                return stream.read(64000).decode('utf-8','replace')
        if op=='control':
            # Keep this wire protocol independent of desktop callbacks and local CMD.
            action=req.get('action')
            allowed={'sequence','frame_preview','preview','server','start','pause','after','info','cancel','up','down',
                     'skip','octane','resume','restart','remove','edit','duplicate'}
            if action not in allowed:raise PermissionError('Restricted')
            fields={'op','action','id'}
            if action=='start':fields.add('schedule')
            if action=='frame_preview':
                fields.add('frame')
                if type(req.get('frame')) is not int:raise ValueError('Invalid frame')
            if action in ('resume','restart'):
                fields.add('output_choice')
                if req.get('output_choice') not in ('overwrite','new',None):raise ValueError('Invalid output choice')
            if action in ('edit','duplicate'):fields.update(('name','start','end','use_octane'))
            if body or set(req)-fields:raise PermissionError('Unexpected control data')
            return self.submit(req)
        if op in ('results','read'):
            output=Path(self.submit(dict(action='result_path',id=req['id'])))
            if not output.is_dir():raise ValueError('No output yet')
            if op=='results':return scan(output)
            file=safe(output,req['name'])
            with file.open('rb') as src:
                src.seek(int(req['offset']))
                return base64.b64encode(src.read(CHUNK)).decode()
        if op=='status': return self.submit(None)
        with self.lock:
            if op in ('offset','write'):
                key=req['hash']
                if not re.fullmatch('[a-f0-9]{64}',key): raise ValueError('Invalid digest')
                size=int(req['size'])
                if not 0<=size<=20*1024**3:raise ValueError('File too large')
                blob=self.blobs/key
                blob.parent.mkdir(parents=True,exist_ok=True)
                tmp=blob.with_suffix('.part')
                if blob.exists():
                    if op!='offset' or digest(blob)==key: return size
                    blob.unlink()
                offset=tmp.stat().st_size if tmp.exists() else 0
                if size-offset>self.remaining or size-offset+1024**3>shutil.disk_usage(self.cache).free:
                    raise ValueError('Transfer quota or free space exceeded')
                if op=='write':
                    if req['offset']!=offset or offset+len(body)>size: raise ValueError('Retry transfer')
                    with tmp.open('ab') as stream: stream.write(body)
                    offset+=len(body)
                    self.remaining-=len(body)
                if offset==size:
                    tmp.touch(exist_ok=True)
                    if digest(tmp)!=key:
                        tmp.unlink()
                        raise ValueError('Checksum mismatch. Retry transfer.')
                    tmp.replace(blob)
                return offset
            if op!='queue':raise ValueError('Unknown operation')
            job=req['id']
            if not isinstance(req.get('name'),str) or not 1<=len(req['name'])<=256:raise ValueError('Invalid name')
            if not all(type(req.get(k)) is int and -1048574<=req[k]<=1048574 for k in ('start','end')) or req['end']<req['start']:raise ValueError('Invalid range')
            if not re.fullmatch('[0-9a-f]{32}',job):raise ValueError('Invalid job')
            base=self.cache/'jobs'/job
            base.mkdir(parents=True,exist_ok=True)
            owner=base/'.session'
            if owner.exists():
                if owner.read_text()!=self.session_id:raise PermissionError('Different session')
            elif any(base.iterdir()):raise PermissionError('Job already exists')
            else:owner.write_text(self.session_id)
            if req['files'] is None:
                if not self.shared:raise ValueError('Shared project folder not configured')
                project=self.shared
            else:
                if set(req['files'])!={req['blend']} or Path(req['blend']).suffix.lower()!='.blend':
                    raise ValueError('One .blend file per job')
                project=base/'source'
                if not project.exists():
                    with TemporaryDirectory(dir=base) as tmp:
                        stage=Path(tmp)/'source'
                        if len(req['files'])>50000:raise ValueError('Too many files')
                        for name,key in req['files'].items():
                            if not re.fullmatch('[0-9a-f]{64}',key):raise ValueError('Invalid hash')
                            size=(self.blobs/key).stat().st_size
                            if size>self.remaining or size+1024**3>shutil.disk_usage(self.cache).free:raise ValueError('Snapshot quota exceeded')
                            self.remaining-=size
                            target=safe(stage,name)
                            target.parent.mkdir(parents=True,exist_ok=True)
                            with (self.blobs/key).open('rb') as src,target.open('xb') as dst:
                                shutil.copyfileobj(src,dst,CHUNK)
                            if digest(target)!=key:raise ValueError('Snapshot checksum mismatch')
                        stage.rename(project)
            blend=safe(project,req['blend'])
            if not blend.is_file() or blend.suffix.lower()!='.blend':raise ValueError('Missing .blend')
            row={k:req[k] for k in ('name','start','end','use_octane')}
            row.update(blend=str(blend),output=str(base/'output'),id=job)
            return self.submit(row)

class Client:
    """One accepted TLS session, with serialized request/response pairs."""
    def __init__(self,hub,conn,ip,name,guard):
        self.hub,self.conn=hub,conn
        self.address=ip+' · '+secrets.token_hex(6)
        self.name=name
        self.label=f'{name} · {self.address[-6:]}'
        self.expires=time.monotonic()+PAIR_SECONDS
        self.lock=guard
        self.closed=self.paired=False
        self.attempts=0

    def close(self):
        self.closed=True
        with self.hub.lock:self.hub.pending.pop(self.address,None)
        self.hub.drop(self.conn)

    def pair(self,code):
        with self.lock:
            if self.paired or self.closed or self.hub.closed:raise PermissionError('Invalid session')
            if time.monotonic()>=self.expires:
                self.close()
                raise TimeoutError('Pairing expired')
            code=code.replace('-','').replace(' ','')
            if not re.fullmatch('[0-9]{8}',code) or not secrets.compare_digest(code,pairing_code(self.conn)):
                self.attempts+=1
                if self.attempts>=3:self.close()
                raise PermissionError('配對碼不符')
            with self.hub.lock:self.hub.pending.pop(self.address,None)
            try:
                self.conn.settimeout(min(90,max(.1,self.expires-time.monotonic())))
                send_packet(self.conn,b'pair')
                if receive(self.conn,16)!=b'approved' or time.monotonic()>=self.expires:
                    raise PermissionError('Pairing declined')
                self.paired=True
            except (OSError,ValueError):
                self.close()
                raise PermissionError('配對已取消，請重新申請') from None

    def call(self,op,body=b'',**kw):
        with self.lock:
            if self.closed or self.hub.closed or not self.paired:raise PermissionError('Disconnected')
            try:
                self.conn.settimeout(60)
                send_packet(self.conn,json.dumps(dict(op=op,**kw)).encode()+b'\n'+body)
                result=json.loads(receive(self.conn))
                if not isinstance(result,dict):raise ValueError('Invalid response')
            except (OSError,ValueError):
                self.close()
                raise
            if 'error' in result:raise ValueError(result['error'])
            value=result['value']
            if op=='status' and isinstance(value,dict):
                name=value.get('machine')
                rows=value.get('rows')
                if (not isinstance(name,str) or not name.strip() or len(name)>128 or not name.isprintable()
                        or not isinstance(rows,list) or len(rows)>50000
                        or type(value.get('control')) is not bool or type(value.get('armed')) is not bool
                        or not isinstance(value.get('summary'),str) or 'active' not in value):
                    raise ValueError('Invalid receiver status')
                for row in rows:
                    if (not isinstance(row,dict) or not isinstance(row.get('id'),str)
                            or not isinstance(row.get('name'),str) or not isinstance(row.get('status'),str)
                            or type(row.get('start')) is not int or type(row.get('end')) is not int
                            or not isinstance(row.get('output'),str)
                            or type(row.get('count')) is not int):
                        raise ValueError('Invalid receiver task')
                    row.pop('completed',None)
                    row.pop('thumbnail',None)
            if op=='control' and kw.get('action')=='sequence':
                if not isinstance(value,list) or len(value)>4096 or any(type(f) is not int or abs(f)>1048574 for f in value):
                    raise ValueError('Invalid remote frames')
            return value

    def send(self,task,root,copy,job,progress,confirmed=None):
        root=Path(root).resolve()
        relative=Path(task['blend']).resolve().relative_to(root).as_posix()
        files=None
        if copy:
            manifest=blend_manifest(task['blend'])
            if relative not in manifest:raise ValueError('Selected .blend is excluded')
            if confirmed is not None and manifest!=confirmed:raise ValueError('Project changed. Review again.')
            files={}
            for i,(name,(key,size,stamp)) in enumerate(manifest.items(),1):
                path=safe(root,name)
                files[name]=key
                offset=self.call('offset',hash=key,size=size)
                if type(offset) is not int or not 0<=offset<=size:raise ValueError('Invalid upload offset')
                progress(f'{i}/{len(manifest)}  {name}')
                with path.open('rb') as src:
                    src.seek(offset)
                    while offset<size:
                        block=src.read(min(CHUNK,size-offset))
                        if not block:raise ValueError('Source changed')
                        ack=self.call('write',block,hash=key,size=size,offset=offset)
                        if type(ack) is not int or ack!=offset+len(block):raise ValueError('Invalid upload response')
                        offset=ack
                        progress(f'{i}/{len(manifest)}  {offset*100//size}%  {name}')
            if blend_manifest(task['blend'])!=manifest:raise ValueError('Source changed. Please retry.')
        return self.call('queue',id=job,files=files,blend=relative,
                         **{k:task.get(k,False) for k in ('name','start','end','use_octane')})

    def download(self,job,folder):
        if not re.fullmatch('[0-9a-f]{32}',job):raise ValueError('Invalid job')
        files=self.call('results',id=job)
        if not files:raise ValueError('No files')
        if not isinstance(files,dict) or len(files)>50000 or any(not isinstance(v,list) or len(v)!=3 or type(v[1]) is not int or v[1]<0 for v in files.values()):
            raise ValueError('Invalid output manifest')
        for name in files:
            if Path(name).suffix.lower() not in RENDER_TYPES:raise ValueError('Only rendered images can be downloaded')
        if sum(v[1] for v in files.values())>min(20*1024**3,shutil.disk_usage(folder).free-1024**3):
            raise ValueError('Download exceeds free space or 20 GiB limit')
        target=folder/('Render-'+job)
        with TemporaryDirectory(dir=folder) as tmp:
            stage=Path(tmp)/'output'
            for name,(key,size,_) in files.items():
                path=safe(stage,name)
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('xb') as dst:
                    while dst.tell()<size:
                        block=base64.b64decode(self.call('read',id=job,name=name,offset=dst.tell()),validate=True)
                        if not block or dst.tell()+len(block)>size:raise ValueError('Output changed')
                        dst.write(block)
                if digest(path)!=key:raise ValueError('Output changed')
            if target.exists():raise FileExistsError(str(target))
            stage.rename(target)
        return target

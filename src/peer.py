"""Opt-in direct worker. TLS certificate pin and a per-session invitation."""
import base64, hashlib, http.client, http.server, json, os, re, secrets, shutil, socket, ssl, threading
import select, time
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

class Worker(http.server.ThreadingHTTPServer):
    def __init__(self, address, cache, shared, submit, *, approve=None, reverse=None):
        if address[0]!='127.0.0.1' and approve is None:
            raise PermissionError('Device approval required')
        self.approve = approve
        self.pair_lock = threading.Lock()
        self.bound_peer = None
        self.pair_expiry = __import__('time').monotonic()+600
        self.session_id = secrets.token_hex(16)
        self.cache=Path(cache).resolve()
        self.blobs=self.cache/'files'
        if approve:self.blobs=self.blobs/self.session_id
        self.shared=Path(shared).resolve() if shared else None
        self.submit=submit
        self.lock=threading.Lock()
        self.limit=threading.BoundedSemaphore(6)
        self.remaining=20*1024**3
        self.closed=False
        self.cache.mkdir(parents=True,exist_ok=True)
        self.ctx,pin=certificate()
        self.token=secrets.token_urlsafe(32)
        self.invite=pin+'.'+self.token
        self.reverse=reverse
        super().__init__(address,Handler,bind_and_activate=not reverse)
        if reverse:
            self.server_port=address[1]
            for _ in range(3):
                threading.Thread(target=self.connect_back,daemon=True).start()
        else:
            threading.Thread(target=self.serve_forever,daemon=True).start()

    def connect_back(self):
        # Each HTTP request uses a fresh socket. Keep spare connections for polling.
        while not self.closed and self.invite_valid():
            try:
                with socket.create_connection(self.reverse,4,source_address=(self.server_address[0],0)) as sock:
                    while not self.closed:
                        if not self.invite_valid():return
                        if select.select([sock],[],[],0.5)[0]:
                            if not sock.recv(1,socket.MSG_PEEK):
                                if self.bound_peer:return
                                break
                            self.finish_request(sock,self.reverse)
                            break
                    if self.bound_peer and sock.fileno()==-1:continue
            except OSError:
                if self.bound_peer:return
            time.sleep(1)

    def invite_valid(self):
        return self.bound_peer is not None or (self.invite and time.monotonic()<self.pair_expiry)

    def process_request(self,request,address):
        from wifi import local
        if (address[0]!='127.0.0.1' and not local(address[0])) or not self.limit.acquire(False):
            self.shutdown_request(request)
            return
        super().process_request(request,address)

    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:self.limit.release()

    def finish_request(self,request,address):
        request.settimeout(60)
        try:
            with self.ctx.wrap_socket(request,server_side=True) as conn:
                super().finish_request(conn,address)
        except (ConnectionError,ssl.SSLError,TimeoutError):pass

    def close(self):
        self.closed=True
        self.token=secrets.token_urlsafe(32)
        if not self.reverse:self.shutdown()
        self.server_close()

    def authorize(self, token, ip, client_id):
        if not self.approve:
            return not self.closed and secrets.compare_digest(self.token,token)
        with self.pair_lock:
            if self.closed or not secrets.compare_digest(self.token,token):
                return False
            if self.bound_peer:
                return self.bound_peer==(ip,client_id)
            if not re.fullmatch('[a-f0-9]{48}',client_id) or __import__('time').monotonic()>self.pair_expiry:
                return False
            if not self.approve(ip) or self.closed:
                self.invite=''
                self.token=secrets.token_urlsafe(32)
                return False
            self.bound_peer=(ip,client_id)
            self.invite=''
            return True

    def process(self,req,body):
        if self.closed:raise PermissionError('Disconnected')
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
            if self.approve:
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

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        if not self.server.authorize(self.headers.get('Authorization',''),self.client_address[0],self.headers.get('X-Device','')):
            length=self.headers.get('Content-Length','')
            if length.isdigit() and len(length)<5:self.rfile.read(int(length))
            self.send_error(403)
            return
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<=16*CHUNK:raise ValueError('Request size limit')
            raw=self.rfile.read(n)
            header,_,body=raw.partition(b'\n')
            result={'value':self.server.process(json.loads(header),body)}
        except Exception as exc:result={'error':str(exc)}
        data=json.dumps(result).encode()
        self.send_response(200)
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

class Client:
    listener=None

    def wait_for_worker(self,ip,port):
        self.listener=socket.create_server((ip,port),backlog=6)
        self.closed=False
        self.listener.settimeout(20)

    def close(self):
        self.closed=True
        if self.listener:self.listener.close()

    def __init__(self,address,invite):
        self.closed=False
        self.device=secrets.token_hex(24)
        self.address=address
        self.pin,self.token=invite.split('.')
    def call(self,op,body=b'',**kw):
        if self.closed:raise ConnectionError('Disconnected')
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname=False
        ctx.verify_mode=ssl.CERT_NONE
        conn=http.client.HTTPSConnection(self.address,timeout=6,context=ctx)
        try:
            if self.listener:
                from wifi import local
                raw,(ip,_)=self.listener.accept()
                with raw:
                    if not (local(ip) or ip=='127.0.0.1'):raise PermissionError('Private network only')
                    raw.settimeout(6)
                    conn.sock=ctx.wrap_socket(raw)
            else:conn.connect()
            if not secrets.compare_digest(hashlib.sha256(conn.sock.getpeercert(True)).hexdigest(),self.pin):
                raise ValueError('Worker certificate mismatch')
            conn.sock.settimeout(15 if op=='control' and kw.get('action') in ('preview','sequence','frame_preview') else 40 if op=='status' else 600)
            conn.request('POST','/',json.dumps(dict(op=op,**kw)).encode()+b'\n'+body,{'Authorization':self.token,'X-Device':self.device})
            response=conn.getresponse()
            if response.status!=200:raise PermissionError('Worker rejected connection')
            if response.length is None or not 0<response.length<=16*CHUNK:
                raise ValueError('Invalid response size')
            result=json.loads(response.read())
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
        finally:conn.close()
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

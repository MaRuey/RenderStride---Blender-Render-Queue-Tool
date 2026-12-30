"""Remote board reuses the overview renderer without owning local queue commands."""
import tkinter as tk
from ui_text import ttk
from dashboard import Dashboard, lane


class RemoteApp:
    def __init__(self, network):
        self.network = network

    def __getattr__(self, name):
        return getattr(self.network.app, name)

    @property
    def tree(self): return self.network.table

    def thumbnail(self, task):
        client = self.network.client
        if not client: return None
        return self.network.app.__dict__.get('remote_images', {}).get('remote:'+client.address+':'+task['id'])


class NetworkBoard(Dashboard):
    def __init__(self, network, parent):
        self.network = network
        self.app = RemoteApp(network)
        d = network.app.dashboard
        for name in ('base','panel','text','muted','line','colors','tints','hover','name_font','small_font'):
            setattr(self, name, getattr(d,name))
        self.query=network.filters.query
        self.remote_only=True
        self.mode, self.filter = 'board', None
        self.offsets = [0]*5
        self.groups = [[] for _ in range(5)]
        self.counts = [0]*5
        self.positions = {}
        self.folds, self.goals, self.animations = {}, {}, {}
        self.drag = self.guide = None
        self.frame = ttk.Frame(parent)
        self.board = tk.Canvas(self.frame, highlightthickness=0, takefocus=True, height=340)
        self.board.pack(fill='both',expand=True)
        self.bars = [ttk.Scrollbar(self.board,command=lambda *args,k=i:self.scroll_to(*args,index=k)) for i in range(5)]
        self.board.bind('<Configure>',self.draw_board)
        for event in ('<MouseWheel>','<Button-4>','<Button-5>'): self.board.bind(event,self.wheel)
        self.board.bind('<Button-1>',self.select)
        self.board.bind('<Double-1>',lambda e:self.select(e,True))

    @staticmethod
    def category(task): return None

    def refresh(self):
        d=self.network.app.dashboard
        for name in ('base','panel','text','muted','line','colors','tints','hover'):
            setattr(self,name,getattr(d,name))
        self.groups = [[] for _ in range(5)]
        self.counts = [0]*5
        self.positions = {}
        state=self.network.last_state or {}
        rows=getattr(self.network.filters,'matches',list(self.network.rows.values()))
        for i, task in enumerate(rows,1):
            row=dict(task,remote=state.get('machine',''),updated_seconds=0)
            self.groups[lane(task)].append(row)
            self.counts[lane(task)]+=1
            self.positions[row['id']]=i
        self.filter=self.network.filters.kind
        self.draw_board()

    def select(self,event,double=False):
        row=self.hit(event)
        if not row:return
        self.network.table.selection_set(row['id'])
        self.network.table.focus(row['id'])
        if self.thumbnail_at(event.x,event.y):
            if not double:self.network.open_remote_sequence(row)
        elif double:
            self.network.action('download' if row.get('status')=='完成' else 'edit')
        self.draw_board()

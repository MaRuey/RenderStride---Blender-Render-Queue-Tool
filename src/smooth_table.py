"""Virtualized task table with pixel scrolling and a fixed header.

Only visible cells are painted. Updating progress never resets either offset.
The small Treeview-compatible surface keeps render scheduling independent of UI.
"""
from bisect import bisect_right
import tkinter as tk
from tkinter import ttk, font as tkfont
from ui_text import tr


def rounded(source,width,height):
    # Copy the preview so the full-size source remains unchanged.
    import math
    width,height=max(1,int(width)),max(1,int(height))
    cache=source.__dict__.setdefault('_rounded',{})
    key=width,height
    if key in cache:return cache[key]
    out=tk._default_root.fit_thumbnail(source,width,height)
    w,h=out.width(),out.height()
    r=min(9,w//2,h//2)
    for y in range(r):
        for x in range(r):
            if (x-r+.5)**2+(y-r+.5)**2>r*r:
                for i in (x,w-1-x):
                    for j in (y,h-1-y):out.transparency_set(i,j,True)
    if len(cache)>3:cache.clear()
    cache[key]=out
    return out


class SmoothTaskTable(ttk.Frame):
    def __init__(self, master, columns=(), **kwargs):
        self._style = kwargs.pop('style', 'Local.Treeview')
        self.extended = kwargs.get('selectmode') == 'extended'
        self._anchor = None
        for key in ('show', 'selectmode', 'height'):
            kwargs.pop(key, None)
        super().__init__(master, **kwargs)
        self.columns = tuple(columns)
        self.column_ids = ('#0',) + self.columns
        self._columns = {c: dict(width=100, minwidth=40, stretch=False, anchor='w') for c in self.column_ids}
        self._headings = {}; self._items = {}; self._roots = []; self._tags = {}
        self._selection = (); self._focus = ''; self._flat = []; self._tops = [0]
        self.octane_box_size = 20
        self._x = self._y = 0.0; self._zoom = 1.0; self._rowheight = 119
        self._yscroll = self._xscroll = None; self._paint_pending = False
        self.colors = dict(base='#262626', panel='#3c3c3c', foreground='#e7e7e7', muted='#aaaaaa', selected='#515151', selected_text='#ffffff', line='#505050')
        self.font = tkfont.nametofont('TkDefaultFont').copy()
        self.base_font_size = int(self.font.cget('size'))
        self.header = tk.Canvas(self, cursor='arrow',height=30, highlightthickness=0)
        self.body = tk.Canvas(self,cursor='arrow',highlightthickness=0,takefocus=True)
        self.header.pack(fill='x'); self.body.pack(fill='both', expand=True)
        super().bind('<Configure>', lambda e: self._schedule())
        self.body.bind('<Button-1>', self._click)
        self.body.bind('<MouseWheel>', self._wheel)
        self.body.bind('<Button-4>', lambda e: self._linux_wheel(e, -1))
        self.body.bind('<Button-5>', lambda e: self._linux_wheel(e, 1))
        self.body.bind('<Up>', lambda e: self._key(-1)); self.body.bind('<Down>', lambda e: self._key(1))
        self.body.bind('<Left>', lambda e: self._fold(False))
        self.body.bind('<Right>', lambda e: self._fold(True))
        self.body.bind('<Home>', lambda e: self._edge(False)); self.body.bind('<End>', lambda e: self._edge(True))
        self.body.bind('<Prior>', lambda e: self.yview('scroll', -1, 'pages'))
        self.body.bind('<Next>', lambda e: self.yview('scroll', 1, 'pages'))
        self.header.bind('<Button-1>', self._resize_start)
        self.header.bind('<B1-Motion>', self._resize_drag)
        for event in ('<ButtonRelease-1>','<Unmap>','<Escape>'):
            self.header.bind(event,self._resize_end)
        self._resize = None
        self.hot_check=None
        self.body.bind('<Motion>',self.check_hover,add='+')
        self.body.bind('<Leave>',lambda e:self.check_hover(),add='+')

    def check_hover(self,e=None):
        hot=None
        if e and self._col_id(self.identify_column(e.x)) in ('include','octane'):
            hot=self.identify_row(e.y)
        if hot!=self.hot_check:
            self.hot_check=hot
            self._schedule()

    def __getitem__(self, key):
        if key == 'columns': return self.columns
        return super().__getitem__(key)

    def cget(self, key):
        if key == 'style': return self._style
        return super().cget(key)

    def configure(self, cnf=None, **kw):
        if cnf: kw.update(cnf)
        if 'yscrollcommand' in kw: self._yscroll = kw.pop('yscrollcommand')
        if 'xscrollcommand' in kw: self._xscroll = kw.pop('xscrollcommand')
        if kw: super().configure(**kw)
        if hasattr(self, '_paint_pending'): self._schedule()
    config = configure

    def bind(self, sequence=None, func=None, add=None):
        if hasattr(self, 'body'): return self.body.bind(sequence, func, add)
        return super().bind(sequence, func, add)

    def heading(self, column, **kw):
        if kw: self._headings[column] = kw.get('text', ''); self._schedule()
        return self._headings.get(column, '')

    def column(self, column, option=None, **kw):
        column = self._col_id(column)
        if kw: self._columns[column].update(kw); self._schedule()
        return self._columns[column].get(option) if option else self._columns[column].copy()

    def _col_id(self, column):
        if column.startswith('#') and column != '#0': return self.columns[int(column[1:])-1]
        return column

    def tag_configure(self, name, **kw):
        self._tags.setdefault(name, {}).update(kw); self._schedule()

    def get_children(self, item=''):
        return tuple(self._roots if not item else self._items[item]['children'])

    def exists(self, item): return item in self._items
    def parent(self, item): return self._items[item]['parent']
    def index(self, item): return list(self.get_children(self.parent(item))).index(item)

    def insert(self, parent, index, iid=None, **kw):
        item = iid or f'row-{len(self._items)}'
        self._items[item] = dict(parent=parent, children=[], values=(), text='', image='', tags=(), open=False)
        self._items[item].update(kw)
        siblings = self._roots if not parent else self._items[parent]['children']
        siblings.insert(len(siblings) if index == 'end' else int(index), item)
        self._schedule(); return item

    def item(self, item, option=None, **kw):
        if kw and any(self._items[item].get(k) != v for k, v in kw.items()):
            self._items[item].update(kw); self._schedule()
        return self._items[item].get(option) if option else self._items[item].copy()

    def set(self, item, column=None, value=None):
        row = self._items[item]; index = self.columns.index(self._col_id(column))
        if value is not None:
            values = list(row['values']); values.extend([''] * max(0, index+1-len(values)))
            values[index] = value; row['values'] = tuple(values); self._schedule()
        return row['values'][index] if index < len(row['values']) else ''

    def move(self, item, parent, index):
        siblings = self._roots if not self.parent(item) else self._items[self.parent(item)]['children']
        siblings.remove(item); self._items[item]['parent'] = parent
        siblings = self._roots if not parent else self._items[parent]['children']
        siblings.insert(len(siblings) if index == 'end' else int(index), item); self._schedule()

    def delete(self, *items):
        for item in items:
            for child in list(self.get_children(item)): self.delete(child)
            siblings = self._roots if not self.parent(item) else self._items[self.parent(item)]['children']
            siblings.remove(item); self._items.pop(item)
            self._selection = tuple(x for x in self._selection if x != item)
            if self._focus == item: self._focus = ''
        self._schedule()

    def focus(self, item=None):
        if item is not None: self._focus = item
        return self._focus

    def selection(self): return self._selection
    def selection_set(self, items):
        if isinstance(items, str): items = (items,)
        self._selection = tuple(x for x in items if x in self._items)
        self._schedule(); self.body.event_generate('<<TreeviewSelect>>')

    def _layout(self):
        self._flat = []; self._tops = [0]
        self.headers={}
        self.members={}
        self.folder_bounds=[]
        controller=getattr(self,'categories',None)
        if controller:
            buckets={}
            for key,name in controller.category_rows:
                if key in self._items and (self.allowed is None or key in self.allowed):
                    buckets.setdefault(name or (key,),[]).append(key)
            for name,keys in buckets.items():
                if isinstance(name,tuple):
                    self._flat.append(keys[0])
                    self._tops.append(self._tops[-1]+self._rowheight)
                    continue
                hd=':completed' if name is controller.auto_done else ('group',name)
                frac=controller.fraction('list',name)
                self.headers[hd]=(name,len(keys),frac)
                top=self._tops[-1]
                self._flat.append(hd)
                self._tops.append(self._tops[-1]+37)
                height=round(len(keys)*self._rowheight*frac)
                for key in keys:
                    if height<=0:break
                    self.members[key]=name
                    self._flat.append(key)
                    self._tops.append(self._tops[-1]+min(height,self._rowheight))
                    height-=self._rowheight
                if frac>0:
                    foot=('end',name)
                    self.headers[foot]=(name,len(keys),frac)
                    self._flat.append(foot)
                    self._tops.append(self._tops[-1]+max(1,round(18*frac)))
                self.folder_bounds.append((name,top,self._tops[-1]-round(7*frac)-1))
            return
        def walk(parent):
            for item in self.get_children(parent):
                if getattr(self,'allowed',None) is not None:
                    if item not in self.allowed:continue
                self._flat.append(item)
                height = max(30, round(32*self._zoom)) if self._items[item]['children'] else self._rowheight
                self._tops.append(self._tops[-1]+height)
                if self._items[item]['open']: walk(item)
        if getattr(self,'allowed',None) is not None:
            for item in self._roots:
                if item in self.allowed:
                    self._flat.append(item)
                    self._tops.append(self._tops[-1]+self._rowheight)
                elif self._items[item]['children']:walk(item)
        else:walk('')

    def folder_at(self,y):
        self._layout()
        i=bisect_right(self._tops,y+self._y)-1
        if 0<=i<len(self._flat) and self._flat[i] in self.headers:
            return self.headers[self._flat[i]][0]

    def identify_row(self, y):
        self._layout()
        i = bisect_right(self._tops, y+self._y)-1
        if i<0 or i>=len(self._flat) or self._flat[i] in self.headers:return ''
        if self._flat[i] in self.members and self._tops[i+1]-self._tops[i]<self._rowheight:return ''
        return self._flat[i]

    def identify_column(self, x):
        end = 0
        for i, c in enumerate(self.column_ids):
            end += self._columns[c]['width']
            if x+self._x < end: return f'#{i}'
        return ''

    def identify_region(self, x, y):
        c = self.identify_column(x)
        return ('tree' if c == '#0' else 'cell') if c and self.identify_row(y) else 'nothing'

    def bbox(self, item, column=None):
        self._layout()
        if item not in self._flat: return ()
        i = self._flat.index(item); y = self._tops[i]-self._y
        col = self._col_id(column or '#0'); x = -self._x
        for c in self.column_ids:
            if c == col: return (x, y, self._columns[c]['width'], self._tops[i+1]-self._tops[i])
            x += self._columns[c]['width']

    def see(self, item):
        self._layout()
        if item not in self._flat: return
        i = self._flat.index(item); height = self.body.winfo_height()
        if self._tops[i] < self._y: self._y = self._tops[i]
        elif self._tops[i+1] > self._y+height: self._y = self._tops[i+1]-height
        self._schedule()

    def _view(self, axis, args):
        self._layout()
        total = self._tops[-1] if axis == 'y' else sum(c['width'] for c in self._columns.values())
        viewport = self.body.winfo_height() if axis == 'y' else self.body.winfo_width()
        offset = self._y if axis == 'y' else self._x
        if not args: return (offset/max(1,total), min(1,(offset+viewport)/max(1,total)))
        if args[0] == 'moveto': offset = float(args[1])*total
        elif args[0] == 'scroll': offset += float(args[1])*(viewport*.9 if args[2] == 'pages' else 16)
        offset = max(0, min(offset, max(0, total-viewport)))
        if axis == 'y': self._y = offset
        else: self._x = offset
        self._schedule()

    def yview(self, *args): return self._view('y', args)
    def xview(self, *args): return self._view('x', args)

    def _wheel(self, event):
        if event.state & 4: return # the specific Ctrl binding handles zoom
        axis = 'x' if event.state & 1 else 'y'
        self._view(axis, ('scroll', -event.delta/120*2.5, 'units')); return 'break'

    def _linux_wheel(self, event, direction):
        if event.state & 4: return
        self._view('x' if event.state & 1 else 'y', ('scroll', direction*2.5, 'units')); return 'break'

    def _click(self, event):
        self.body.focus_set()
        self.pressed_row=None
        self._layout()
        i=bisect_right(self._tops,event.y+self._y)-1
        if 0<=i<len(self._flat) and self._flat[i] in self.headers:
            self._focus=''
            self.selection_set(())
            if self._flat[i]==':completed' or self._flat[i][0]=='group':
                self.categories.fold('list',self.headers[self._flat[i]][0])
            return 'break'
        item = self.identify_row(event.y)
        self.pressed_row=item
        if item:
            self._focus = item
            self.select_click(item, getattr(event, 'state', 0))

    def select_click(self, item, state=0, rows=None):
        if rows is None:
            self._layout()
            rows = [k for k in self._flat if k not in self.headers]
        if not self.extended:
            self.selection_set(item)
        elif state & 1 and self._anchor in rows and item in rows:
            a, b = sorted((rows.index(self._anchor), rows.index(item)))
            selected = set(self._selection) if state & 4 else set()
            selected.update(rows[a:b+1])
            self.selection_set([k for k in rows if k in selected])
        elif state & 4:
            selected = set(self._selection)
            selected.symmetric_difference_update([item])
            self.selection_set([k for k in rows if k in selected])
            self._anchor = item
        else:
            if item not in self._selection: self.selection_set(item)
            self._anchor = item

    def _fold(self, is_open):
        if self._focus and self._items[self._focus]['children']:
            self.item(self._focus, open=is_open)
            self.body.event_generate('<<TreeviewOpen>>' if is_open else '<<TreeviewClose>>')
        return 'break'

    def _key(self, delta):
        self._layout()
        if not self._flat: return 'break'
        i = self._flat.index(self._focus) if self._focus in self._flat else 0
        i=max(0,min(len(self._flat)-1,i+delta))
        while 0<=i<len(self._flat) and self._flat[i] in self.headers:i+=delta
        if i<0 or i>=len(self._flat):return 'break'
        item=self._flat[i]
        self.focus(item); self.selection_set(item); self.see(item); return 'break'

    def _edge(self, last):
        self._layout()
        rows=[k for k in self._flat if k not in self.headers]
        if rows:
            item = rows[-1 if last else 0]; self.focus(item); self.selection_set(item); self.see(item)
        return 'break'

    def _separator(self, x):
        end = -self._x
        for c in self.column_ids:
            end += self._columns[c]['width']
            if self._columns[c]['width'] and abs(end-x) < 6: return c
        return None

    def _resize_start(self, event):
        col = self._separator(event.x)
        self._resize = (col, event.x, self._columns[col]['width']) if col else None

    def _resize_drag(self, event):
        if self._resize:
            self.header.configure(cursor='sb_h_double_arrow')
            col, x, width = self._resize
            self._columns[col]['width'] = max(self._columns[col]['minwidth'], width+event.x-x)
            self._schedule()

    def _resize_end(self,event):
        self._resize=None
        self.header.configure(cursor='arrow')

    def set_zoom(self, scale):
        ratio = scale/self._zoom
        self._y *= ratio; self._x *= ratio
        for column in self._columns.values(): column['width'] = max(column['minwidth'], round(column['width']*ratio))
        if self._columns['#0']['width']:self._columns['#0']['width'] = round(176*scale)
        self._zoom = scale; self._rowheight = round(119*scale); self.octane_box_size = round(20*scale)
        sign = -1 if self.base_font_size < 0 else 1
        self.font.configure(size=sign*max(7, round(abs(self.base_font_size)*scale)))
        self._schedule()

    def apply_theme(self, **colors): self.colors.update(colors); self._schedule()

    def _schedule(self):
        if not self._paint_pending:
            self._paint_pending = True; self.after_idle(self._paint)

    def _text(self, canvas, text, x, y, width, color, center=False):
        value = str(text).replace('\n', ' '); available = max(0,width-16)
        if self.font.measure(value) > available:
            lo, hi = 0, len(value)
            while lo < hi:
                m = (lo+hi+1)//2
                if self.font.measure(value[:m]+'…') <= available: lo=m
                else: hi=m-1
            value = value[:lo]+'…' if lo else ''
        canvas.create_text(x+width/2 if center else x+8, y, text=value, font=self.font, anchor='center' if center else 'w', fill=color)

    def _paint(self):
        self._paint_pending = False
        self._layout()
        width, height = self.body.winfo_width(), self.body.winfo_height()
        totalw, totalh = sum(c['width'] for c in self._columns.values()), self._tops[-1]
        self._x = max(0,min(self._x,max(0,totalw-width))); self._y=max(0,min(self._y,max(0,totalh-height)))
        colors=self.colors
        self.header.configure(background=colors['panel']); self.body.configure(background=colors['base'])
        self.header.delete('all'); self.body.delete('all')
        x=-self._x
        for col in self.column_ids:
            w=self._columns[col]['width']
            if not w:continue
            self.header.create_line(x+w-1,7,x+w-1,23,fill=colors['line'])
            self._text(self.header, tr(self._headings.get(col,'')), x, 15, w, colors['foreground'])
            x+=w
        if not self._flat:
            self.body.create_text(width/2, height/2, text=tr(getattr(self,'empty','尚無任務，按「＋ 新增任務」開始。')), font=self.font, fill=colors['muted'])
        # Draw one outline per visible group, even when its heading has scrolled away.
        for name,top,bottom in self.folder_bounds:
            if bottom<self._y or top>=self._y+height or width<5:continue
            from dashboard import box
            accent,tint=self.categories.folder_style(name)
            box(self.body,1,top-self._y,width-2,bottom-self._y,tint,accent,10,tags=('folder_fill','folder_end'))
        first=max(0,bisect_right(self._tops,self._y)-1)
        for i in range(first,len(self._flat)):
            y=self._tops[i]-self._y
            if y>=height: break
            key=self._flat[i]
            h=self._tops[i+1]-self._tops[i]
            if key in self.headers:
                name,count,frac=self.headers[key]
                title=self.categories.folder_text(name)
                accent,tint=self.categories.folder_style(name)
                if key[0]!='end':
                    self._text(self.body,('▾   ' if frac>.5 else '▸   ')+title+'    ·    '+str(count),6,y+h/2,width-12,accent)
                continue
            if key in self.members and h<self._rowheight:
                continue
            row=self._items[key]
            selected=key in self._selection
            if selected:
                self.body.create_rectangle(3,y+1,width-4,y+h-1,fill=self.palette[1][1] if hasattr(self,'palette') else colors['selected'],outline='#5078ff')
            if key not in self.members:self.body.create_line(2,y+h,width-3,y+h,fill=colors['line'])
            fg=colors['foreground'] if selected and hasattr(self,'palette') else colors['selected_text'] if selected else (colors['muted'] if 'skipped' in row['tags'] else colors['foreground'])
            x=-self._x
            for index,col in enumerate(self.column_ids):
                w=self._columns[col]['width']
                if x+w>0 and x<width:
                    # Reserve space inside the first visible data cell, even with thumbnails hidden.
                    if col=='name' and key in self.members and not self._columns['#0']['width']:
                        x+=18
                        w-=18
                    if col=='#0':
                        pad=18 if key in self.members and w>45 else 0
                        if row['children']: self._text(self.body, '▾' if row['open'] else '▸', x,y+h/2,w,fg)
                        elif row['image']: self.body.create_image(x+(w+pad)/2,y+h/2,image=rounded(row['image'],w-16-pad,h-12))
                        else:self._text(self.body,tr(row['text']),x+pad,y+h/2,w-pad,fg if selected else colors['muted'])
                    else:
                        value=row['values'][index-1] if index-1<len(row['values']) else ''
                        if col in ('state','status') and getattr(self,'lanes',{}).get(key)==2:value=tr('已略過')
                        if col in ('online','accept','state','status','updated','eta','version') or (col=='assigned' and value=='本機建立'):value=tr(value)
                        if (col in ('state','status') and key in getattr(self,'lanes',{})) or col in getattr(self,'badges',{}).get(key,{}):
                            from dashboard import box
                            k=getattr(self,'badges',{}).get(key,{}).get(col,getattr(self,'lanes',{}).get(key,0))
                            ink,tint=self.palette
                            size=min(w-8,self.font.measure(value)+22)
                            box(self.body,x+3,y+h/2-12,x+3+size,y+h/2+12,tint[k],radius=11)
                            self._text(self.body,value,x+3,y+h/2,size,ink[k],True)
                        elif col=='name' and row['children']:
                            self._text(self.body,tr(value),x,y+h/2,w,fg)
                        elif col=='name' and key in getattr(self,'lanes',{}) and h>=max(54,2*self.font.metrics('linespace')+8):
                            dy=self.font.metrics('linespace')/2+1
                            self._text(self.body,value,x,y+h/2-dy,w,fg)
                            self._text(self.body,'#'+str(self.order.get(key,i+1)).zfill(3),x,y+h/2+dy,w,fg if selected else colors['muted'])
                        elif col in ('include','octane') and value in ('☐', '☑'):
                            from visuals import check_image
                            img=check_image(self,self.octane_box_size,value=='☑',key==self.hot_check,getattr(self,'locked',False))
                            self.body.create_image(x+w/2,y+h/2,image=img)
                        elif col in ('first','last') and 'include' in self.columns:
                            from dashboard import box
                            box(self.body,x+4,y+8,x+w-4,y+h-8,colors['base'],colors['line'],7)
                            self._text(self.body,value or tr('預設'),x,y+h/2,w,colors['foreground'] if value else colors['muted'],True)
                        else:
                            self._text(self.body,value,x,y+h/2,min(w,width-x-2),fg)
                x+=w
        if self._yscroll:self._yscroll(*self.yview())
        if self._xscroll:self._xscroll(*self.xview())

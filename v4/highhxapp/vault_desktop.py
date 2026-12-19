"""Standalone Tk vault window. Never import from the HTTP server or plugin host."""
import json
import os
from pathlib import Path
import resource
import signal
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import secure_vault as vault, vault_biometry
from .vault_session import Session, locked, private_root, extract_new


class Window:
    def __init__(self,root,name):
        self.root=root
        self.session=None
        self.lock=None
        self.clip=None
        self.last=time.monotonic()
        self.wall=time.time()
        self.minutes=5
        self.failures=0
        self.retry=0
        root.title("HIGHHX Vault")
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.report_callback_exception=self.error
        root.bind_all("<KeyPress>",self.activity,add=True)
        root.bind_all("<ButtonPress>",self.activity,add=True)
        root.bind_all("<Control-l>",lambda event:self.close(),add=True)
        if root.tk.call("tk","windowingsystem")=="aqua":
            root.bind_all("<Command-l>",lambda event:self.close(),add=True)
        self.panel=ttk.Frame(root,padding=18)
        self.panel.pack(fill="both",expand=True)
        self.status=tk.StringVar()
        ttk.Label(root,textvariable=self.status,padding=10,wraplength=520).pack(fill="x")
        self.login(name)
        root.after(500,self.check)

    def activity(self,event):
        if self.expired():
            self.close()
            return "break"
        self.last=time.monotonic()
        self.wall=time.time()

    def expired(self):
        return self.session and max(time.monotonic()-self.last,time.time()-self.wall)>=60*self.minutes

    def check(self):
        if self.expired():
            self.close()
            return
        if self.clip and time.monotonic()>=self.clip[1]:
            self.clear_clip()
        self.root.after(500,self.check)

    def clear_clip(self):
        if self.clip:
            try:
                if self.root.clipboard_get()==self.clip[0]:
                    self.root.clipboard_clear()
                    self.root.update_idletasks()
            except tk.TclError:
                pass
            self.clip=None

    def close(self):
        self.clear_clip()
        self.session=None
        if self.lock:
            self.lock.__exit__(None,None,None)
            self.lock=None
        self.root.destroy()

    def error(self,*_):
        self.status.set("Operation failed. Check the selection, file permissions and available space.")
        try:self.root.bell()
        except tk.TclError:pass

    def reset(self,title):
        for child in self.panel.winfo_children():
            child.destroy()
        self.status.set("")
        ttk.Label(self.panel,text=title,font=("TkDefaultFont",18,"bold")).pack(anchor="w",pady=(0,10))

    def bar(self):
        frame=ttk.Frame(self.panel)
        frame.pack(fill="x",pady=4)
        return frame

    def button(self,bar,text,command):
        button=ttk.Button(bar,text=text,command=command)
        button.pack(side="left",padx=(0,4))
        return button

    def field(self,caption,value="",hidden=False,choices=None,parent=None):
        frame=ttk.Frame(parent or self.panel)
        frame.pack(fill="x",pady=3)
        ttk.Label(frame,text=caption,width=22).pack(side="left")
        if choices is None:
            box=ttk.Entry(frame,show="•" if hidden else "",exportselection=False)
        else:
            box=ttk.Combobox(frame,values=choices,exportselection=False)
        box.insert(0,value)
        box.pack(side="left",expand=True,fill="x")
        if hidden:
            for event in ("<<Copy>>","<<Cut>>"):
                box.bind(event,lambda event:"break")
        return box

    def login(self,name):
        self.root.geometry("520x350")
        self.reset("HIGHHX Vault")
        ttk.Label(self.panel,text="Local encrypted storage · independent review pending").pack(anchor="w",pady=6)
        names=sorted(path.stem for path in private_root().glob("*.hhv") if not path.is_symlink())
        target=self.field("Vault name",name,choices=names)
        master=self.field("Master password",hidden=True)
        repeat=self.field("Confirm for new vault",hidden=True)
        def enter(create,biometry=False):
            if time.monotonic()<self.retry:
                self.status.set("Please wait before retrying.")
                return
            secret=master.get()
            if create and (len(secret)<16 or secret!=repeat.get()):
                self.status.set("Use at least 16 characters and matching passwords.")
                return
            master.delete(0,"end");repeat.delete(0,"end")
            guard=locked(target.get())
            try:
                path=guard.__enter__()
            except BlockingIOError:
                self.status.set("Vault in use. Lock the other window first.")
                return
            try:
                self.session=vault_biometry.open_session(path) if biometry else Session(path,secret,create=create)
            except Exception:
                guard.__exit__(None,None,None)
                self.failures+=1
                wait=min(60,2**min(self.failures,6))
                self.retry=time.monotonic()+wait
                self.status.set(f"Couldn't open vault. Check name and password. Retry in {wait} seconds.")
                return
            self.lock=guard
            self.root.geometry("930x640")
            self.root.minsize(900,610)
            self.last=time.monotonic();self.wall=time.time()
            self.library()
        actions=self.bar()
        self.button(actions,"Unlock",lambda:enter(False))
        self.button(actions,"Create new vault",lambda:enter(True))
        self.button(actions,"Restore backup",self.restore)
        if vault_biometry.available():
            self.button(actions,"Touch ID",lambda:enter(False,True))
        master.bind("<Return>",lambda event:enter(False))
        master.focus_set()

    def restore(self):
        source=filedialog.askopenfilename(parent=self.root,title="Select encrypted HIGHHX backup")
        if not source:return
        dialog=self.dialog("Restore as a new vault")
        name=self.field("New vault name",parent=dialog)
        password=self.field("Backup password",hidden=True,parent=dialog)
        def save():
            try:
                blob=vault.read(Path(source))
                vault.unlock(blob,password.get())
                with locked(name.get()) as path:
                    vault.write(path,blob)
            except Exception:
                password.delete(0,"end")
                messagebox.showerror("Cannot restore","Check backup, password and unused vault name.",parent=dialog)
                return
            result=name.get()
            dialog.destroy()
            self.login(result)
        ttk.Button(dialog,text="Verify and restore",command=save).pack(pady=8)

    def dialog(self,title):
        win=tk.Toplevel(self.root)
        win.title(title)
        win.transient(self.root)
        win.minsize(450,120)
        win.grab_set()
        win.bind("<Escape>",lambda event:win.destroy())
        return win

    def library(self):
        self.reset("HIGHHX Vault · "+self.session.path.stem)
        bar=self.bar()
        self.button(bar,"Lock and exit",self.close)
        self.button(bar,"New item",lambda:self.editor(None))
        self.button(bar,"Health",self.health)
        self.button(bar,"Transfers",self.transfers)
        self.button(bar,"Access history",self.access)
        self.button(bar,"Import",self.import_items)
        self.button(bar,"Backup",self.backup)
        self.button(bar,"Rotate password",self.rotate)
        if vault_biometry.available():
            self.button(self.bar(),"Manage Touch ID",self.biometry)
        ttk.Label(bar,text="Lock after").pack(side="left")
        idle=ttk.Combobox(bar,width=6,state="readonly",values=("1 min","5 min","10 min","15 min"))
        idle.set(str(self.minutes)+" min")
        idle.pack(side="left")
        idle.bind("<<ComboboxSelected>>",lambda event:setattr(self,"minutes",int(idle.get().split()[0])))
        filters=self.bar()
        self.query=tk.StringVar()
        search=ttk.Entry(filters,textvariable=self.query,exportselection=False)
        ttk.Label(filters,text="Search ").pack(side="left")
        search.pack(side="left",fill="x",expand=True)
        self.filters=[]
        for label,values in (("View",["Active","Favorites","Trash","Duplicates","Documents"]),("Folder",["All"]),("Tag",["All"])):
            ttk.Label(filters,text=" "+label+" ").pack(side="left")
            box=ttk.Combobox(filters,state="readonly",values=values,width=13)
            box.current(0);box.pack(side="left")
            box.bind("<<ComboboxSelected>>",lambda event:self.refresh())
            self.filters.append(box)
        frame=ttk.Frame(self.panel);frame.pack(fill="both",expand=True,pady=6)
        self.table=ttk.Treeview(frame,columns=("Title","Kind","Folder","Tags","Versions"),show="headings",selectmode="browse")
        for name,width in zip(self.table["columns"],(260,120,140,150,72)):
            self.table.heading(name,text=name);self.table.column(name,width=width,minwidth=48)
        scroll=ttk.Scrollbar(frame,command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y");self.table.pack(side="left",expand=True,fill="both")
        self.table.bind("<Double-1>",lambda event:self.editor(self.selected()))
        self.table.bind("<Return>",lambda event:self.editor(self.selected()))
        commands=self.bar()
        for label,fn in (("Edit",self.editor),("Reveal",self.reveal),("Copy for 30 s",self.copy),
                         ("TOTP",self.totp),("Favorite",lambda k:self.modify("favorite",k)),
                         ("Versions",self.history),("Developer",self.developer),("Files",self.files),("Trash / Restore",self.trash)):
            self.button(commands,label,lambda f=fn:f(self.selected()))
        self.query.trace_add("write",lambda *_:self.refresh())
        self.refresh()
        search.focus_set()

    def refresh(self):
        scope=self.filters[0].get()
        values=[set(),set()]
        for item in self.session.items.values():
            if item["deleted"]!=(scope=="Trash"):continue
            row=item["versions"][-1]
            values[0].add(row.get("folder",""))
            values[1].update(t.strip() for t in row.get("tags","").split(","))
        filters=[]
        for box,options in zip(self.filters[1:],values):
            index=box.current()
            prior=box.get() if index>0 else None
            choices=sorted(options-{""},key=str.casefold)
            box.configure(values=["All",*choices])
            box.current(1+choices.index(prior) if prior in choices else 0)
            filters.append(box.get() if box.current()>0 else "")
        self.table.delete(*self.table.get_children())
        rows=self.session.filter(self.query.get(),scope,*filters)
        count=0
        for key,row in sorted(rows,key=lambda pair:pair[1]["title"].casefold()):
            item=self.session.items[key]
            self.table.insert("","end",iid=key,values=(("★ " if item["favorite"] else "")+row["title"],
                row["kind"],row["folder"],row["tags"],len(item["versions"])))
            count+=1
        self.status.set(f"{count} items · search runs locally · lock closes the vault process")

    def selected(self):
        if not self.table.selection():
            self.status.set("Select an item first.")
            raise ValueError()
        return self.table.selection()[0]

    def active(self,key):
        item=self.session.items[key]
        if item["deleted"]:
            raise ValueError()
        return item["versions"][-1]

    def modify(self,action,key,value=None):
        self.session.change(action,key,value)
        self.refresh()

    def trash(self,key):
        if self.session.items[key]["deleted"]:
            self.modify("recover",key)
        elif messagebox.askyesno("Trash","Move selected item to encrypted trash?",parent=self.root):
            self.modify("trash",key)

    def editor(self,key):
        current=self.active(key) if key else {}
        self.reset("Edit item" if key else "New item")
        bar=self.bar()
        self.button(bar,"Return without saving",lambda: self.library() if messagebox.askyesno("Discard edits","Return without saving changes?",parent=self.root) else None)
        self.button(bar,"Lock and exit",self.close)
        fields={}
        kinds=["login","totp",*vault.vault_records.TYPES]
        kind=self.field("Type",current.get("kind","login"),choices=kinds)
        if key:
            kind.configure(state="disabled")
        for field,title in (("title","Title"),("account","Account"),("folder","Folder"),("tags","Tags, comma-separated"),("url","Website")):
            fields[field]=self.field(title,current.get(field,""),hidden=field in ("account","url"))
        secret=self.field("Secret",hidden=True)
        generator=self.bar()
        def generate(value):
            secret.delete(0,"end");secret.insert(0,value)
            self.status.set("Generated. Save this item before use.")
        def phrase():
            source=filedialog.askopenfilename(parent=self.root,title="Trusted text list with 4096+ unique words")
            if source:generate(vault.passphrase(source))
        self.button(generator,"Generate password",lambda:generate(vault.password()))
        self.button(generator,"Generate passphrase",phrase)
        self.button(generator,"Import multiline secret",lambda:self.multiline(secret))
        extras=ttk.Frame(self.panel);extras.pack(fill="x")
        extra_fields={}
        def details(*_):
            for widget in extras.winfo_children():widget.destroy()
            extra_fields.clear()
            schema=vault.vault_records.TYPES.get(kind.get())
            if schema and kind.get()!="custom":
                labels=schema[1:]
                self.status.set("Primary secret · "+schema[0]+". Empty secret fields retain existing values on edit.")
            else:
                labels=("notes",)
                self.status.set("Empty secret fields retain existing values on edit.")
            for label in labels:
                extra_fields[label]=self.field(label,hidden=True,parent=extras)
        details()
        if not key:
            kind.configure(state="readonly")
            kind.bind("<<ComboboxSelected>>",details)
        def save():
            row={k:v.get() for k,v in fields.items()}
            row.update(kind=kind.get(),value=secret.get() or current.get("value",""))
            if not row["title"].strip() or not row["value"]:
                self.status.set("Title and secret are required.")
                return
            if row["kind"]=="totp":
                try:vault.otp(row["value"],time.time())
                except ValueError:
                    self.status.set("Enter a valid Base32 TOTP seed.")
                    return
            if row["kind"] in vault.vault_records.TYPES and row["kind"]!="custom":
                previous=json.loads(current.get("notes") or "{}")
                for label,entry in extra_fields.items():
                    if entry.get():previous[label]=entry.get()
                if row["kind"]=="card":
                    import re
                    row["value"]=re.sub("[ -]","",row["value"])
                    if not re.fullmatch("[0-9]{12,19}",row["value"]) or not re.fullmatch("(0[1-9]|1[0-2])/[0-9]{2}",previous.get("expiry MM/YY","")):
                        self.status.set("Check card number and expiration.")
                        return
                if row["kind"]=="environment":
                    import re
                    if not re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]*",previous.get("variable","")):
                        self.status.set("Enter a valid environment variable name.")
                        return
                if previous.get("port") and (not previous["port"].isascii() or not previous["port"].isdigit() or not 1<=int(previous["port"])<=65535):
                    self.status.set("Enter a port between 1 and 65535.")
                    return
                row["notes"]=json.dumps(previous,ensure_ascii=False)
            else:
                notes=extra_fields["notes"].get()
                if row["kind"]=="custom":
                    previous=json.loads(current.get("notes") or "{}")
                    if notes:previous["notes"]=notes
                    row["notes"]=json.dumps(previous,ensure_ascii=False)
                else:row["notes"]=notes or current.get("notes","")
            self.session.change("edit",key,row)
            self.library()
        self.button(bar,"Save item",save)
        fields["title"].focus_set()

    def multiline(self,entry):
        win=self.dialog("Enter multiline secret")
        ttk.Label(win,text="Plaintext visible until this dialog closes.").pack()
        text=tk.Text(win,height=10,width=60,exportselection=False)
        text.pack(fill="both",expand=True)
        def apply():
            value=text.get("1.0","end-1c")
            if len(value)>65536:
                raise ValueError()
            entry.delete(0,"end");entry.insert(0,value);win.destroy()
        ttk.Button(win,text="Apply",command=apply).pack()

    def report(self,title,content,timeout=0):
        win=self.dialog(title)
        text=tk.Text(win,width=70,height=16,wrap="word",exportselection=False)
        text.pack(fill="both",expand=True,padx=10,pady=10)
        text.insert("end",content)
        text.configure(state="disabled")
        text.bind("<<Copy>>",lambda event:"break")
        ttk.Button(win,text="Close",command=win.destroy).pack(pady=8)
        if timeout:win.after(timeout*1000,win.destroy)
        return win

    def reveal(self,key):
        row=self.active(key)
        if not messagebox.askyesno("Reveal item","Display current fields on screen for 15 seconds?",parent=self.root):
            return
        self.session.audit("desktop reveal",key)
        self.report("Fields · 15 seconds",json.dumps(row,indent=2,ensure_ascii=False),15)

    def totp(self,key):
        row=self.active(key)
        if row["kind"].lower() not in ("totp","otp"):
            self.status.set("Choose an item containing a TOTP seed.")
            return
        now=time.time()
        generator,period=vault.otp_parameters(row["value"])
        code=generator.generate(int(now)).decode("ascii")
        self.session.audit("desktop totp",key)
        self.report("One-time code",code,min(15,period-int(now)%period))

    def transfers(self):
        from copy import deepcopy
        from queue import Queue, Empty
        from threading import Thread
        from . import vault_links
        remote=self.session.data.get("remote")
        if not remote:
            messagebox.showinfo("Bind a team membership","Lock Vault and run the isolated Vault CLI team-join with your HTTPS room origin and a dedicated invitation first.",parent=self.root)
            return
        dialog=self.dialog("Expiring OpenPGP transfers")
        ttk.Label(dialog,text=remote["origin"]+" · Requires team membership and verified OpenPGP keys. "
                  "For a security key run team-enroll within five minutes of team-join, then team-login "
                  "in the isolated CLI while Vault is closed. "
                  "Expiry prevents new downloads only. Recipients may retain decrypted copies.",
                  wraplength=550).pack(padx=12,pady=8)
        team=self.field("Team ID",parent=dialog)
        signer=self.field("Signer fingerprint",parent=dialog)
        recipient=self.field("Recipient fingerprint",parent=dialog)
        minutes=self.field("Lifetime in minutes","60",parent=dialog)
        uri=self.field("Transfer link",parent=dialog)
        panel=ttk.Frame(dialog)
        panel.pack(fill="x")
        info=ttk.Label(dialog,text="Select an item in the library before opening to share it.",wraplength=550)
        info.pack(pady=10)
        links=tk.Listbox(dialog,width=78,height=6,exportselection=False)
        links.pack(fill="x")
        def put(value):
            uri.delete(0,"end")
            uri.insert(0,value)
        def pick(event):
            if links.curselection():
                put(links.get(links.curselection()[0]).split()[0])
        links.bind("<<ListboxSelect>>",pick)
        def start(op):
            t,s,r,u=[box.get().strip() for box in (team,signer,recipient,uri)]
            if op=="Share":
                key=self.selected()
                record=self.active(key)
                lifetime=int(minutes.get())
                if not messagebox.askyesno("Confirm encrypted transfer",
                    f"Share the current version of {record['title']} without attachments for {lifetime} minutes?\nTeam {t}\nRecipient {r}\nSigner {s}\nIndependently verify both fingerprints.",parent=dialog):
                    return
                self.session.audit("share-link",key)
                work=lambda:vault_links.publish(remote,t,record,s,r,lifetime)
            elif op=="Receive":
                if not messagebox.askyesno("Verify signer","Import one signed item from this verified fingerprint?\n"+s,parent=dialog):
                    return
                work=lambda:vault_links.receive(remote,u,s)
            elif op=="Revoke":
                if not messagebox.askyesno("Revoke","Prevent future downloads using this link?",parent=dialog):
                    return
                work=lambda:vault_links.revoke(remote,u)
            else:
                work=lambda:vault_links.send(remote,"links",t)
            results=Queue()
            def run():
                try:results.put((True,work()))
                except (Exception,SystemExit):results.put((False,None))
            def finish():
                if not dialog.winfo_exists() or self.expired():return
                try:ok,value=results.get_nowait()
                except Empty:
                    dialog.after(120,finish)
                    return
                for widget in panel.winfo_children():widget.configure(state="normal")
                if not ok:
                    info.configure(text="Transfer failed. Check membership, expiry and local GnuPG keys.")
                    return
                if op=="Receive":
                    data=deepcopy(self.session.data)
                    added=vault.exchange.merge(data["items"],value)
                    self.session.save(data)
                    self.refresh()
                    info.configure(text=f"Imported {added} items.")
                elif op=="Share":
                    put(value)
                    info.configure(text="Send this reference to the intended team member.")
                elif op=="Revoke":
                    links.delete(0,"end")
                    put("")
                    info.configure(text="Revoked.")
                else:
                    links.delete(0,"end")
                    for row in value:
                        links.insert("end",vault_links.reference(t,row["id"])+"  "+time.ctime(row["expires"]))
                    info.configure(text=f"{len(value)} active transfers. Select a link to revoke.")
            for widget in panel.winfo_children():widget.configure(state="disabled")
            info.configure(text="Contacting team server…")
            Thread(target=run,daemon=True).start()
            dialog.after(120,finish)
        for op in ("Share","Receive","My links","Revoke"):
            self.button(panel,op,lambda name=op:start(name))

    def developer(self,key):
        from .vault_developer import reference,use
        row=self.active(key)
        uri=reference(self.session.path.stem,key)
        dialog=self.dialog("Developer access")
        ttk.Label(dialog,text="An opaque reference identifies the item. It cannot unlock the vault.",
                  wraplength=460).pack(padx=12,pady=8)
        display=ttk.Entry(dialog,width=60)
        display.insert(0,uri);display.configure(state="readonly");display.pack(padx=12)
        def copy_reference():
            self.clear_clip()
            self.root.clipboard_clear();self.root.clipboard_append(uri)
            self.status.set("Copied credential reference.")
        ttk.Button(dialog,text="Copy reference",command=copy_reference).pack(pady=6)
        if row["kind"]=="login":
            ttk.Label(dialog,text="Browser sign-in · load the vault-extension directory in Chrome, Chromium or Edge. "
                      "Register its ID with the installed highhx-vault browser chrome EXTENSION_ID command "
                      "(replace chrome with your browser). Lock this window before requesting a fill. "
                      "Use highhx-vault browser chrome revoke to disconnect.",
                      wraplength=460).pack(padx=12,pady=8)
            ttk.Label(dialog,text="Git HTTPS · use a repository-scoped token as the password. "
                      "The saved URL must match the full HTTPS remote including its repository path. "
                      "Lock Vault, then run this in a trusted repository with the installed helper. "
                      "Approval releases the credential to Git for one request.",
                      wraplength=460).pack(padx=12,pady=8)
            command=ttk.Entry(dialog,width=60)
            command.insert(0,"git -c credential.helper= -c credential.useHttpPath=true "
                             "-c 'credential.helper=highhx "+uri+"' -c http.followRedirects=false fetch")
            command.configure(state="readonly")
            command.pack(padx=12,pady=8)
        op={"ssh":"ssh-load","database":"database","environment":"run","api-key":"http"}.get(row["kind"])
        if not op:return
        suffix={"database":" /absolute/path/to/psql","run":" /absolute/path/to/program"}.get(op,"")
        ttk.Label(dialog,text="Lock this vault before CLI use. Run in a trusted terminal.\npython3 -m highhxapp.secure_vault use "+uri+" "+op+suffix,
                  wraplength=460).pack(padx=12,pady=8)
        if op=="ssh-load":
            def load():
                def consent(reason):
                    return messagebox.askyesno("Authorize SSH agent",reason,parent=dialog) and not self.expired()
                try:
                    use(self.session,key,op,consent)
                    self.status.set("SSH key loaded for five minutes.")
                    dialog.destroy()
                except Exception:self.status.set("SSH agent refused the key or authorization was declined.")
            ttk.Button(dialog,text="Load in SSH agent for 5 minutes",command=load).pack(pady=8)

    def copy(self,key):
        row=self.active(key)
        if not messagebox.askyesno("System clipboard","Other apps, clipboard managers and device sync may save this secret. Copy for 30 seconds?",parent=self.root):
            return
        self.session.audit("desktop copy",key)
        self.clear_clip()
        self.root.clipboard_clear()
        self.root.clipboard_append(row["value"])
        self.clip=(row["value"],time.monotonic()+30)
        self.status.set("Clipboard will be cleared in 30 seconds if unchanged.")

    def history(self,key):
        self.active(key)
        versions=self.session.items[key]["versions"]
        dialog=self.dialog("Version history")
        listing=tk.Listbox(dialog,exportselection=False,width=64)
        listing.pack(fill="both",expand=True)
        for i,v in enumerate(versions,1):
            listing.insert("end",f'{i}  {time.ctime(v["time"])}  {v["title"]}')
        def revert():
            if not listing.curselection():return
            if messagebox.askyesno("Restore","Restore these fields as a new version?",parent=dialog):
                self.modify("revert",key,listing.curselection()[0]);dialog.destroy()
        ttk.Button(dialog,text="Restore selected version",command=revert).pack()

    def files(self,key):
        self.active(key)
        dialog=self.dialog("Encrypted attachments")
        listing=tk.Listbox(dialog,exportselection=False,width=64)
        listing.pack(fill="both",expand=True)
        def refresh():
            listing.delete(0,"end")
            for name in self.session.items[key]["files"]:listing.insert("end",name)
        def add():
            path=filedialog.askopenfilename(parent=dialog)
            if path:
                self.modify("attach",key,path);refresh()
        def remove():
            if not listing.curselection():return
            name=listing.get(listing.curselection()[0])
            if messagebox.askyesno("Remove attachment","Permanently remove the selected attachment?",parent=dialog):
                self.modify("detach",key,name);refresh()
        def export():
            if not listing.curselection():return
            name=listing.get(listing.curselection()[0])
            dest=filedialog.asksaveasfilename(parent=dialog,title="Save new unencrypted file",initialfile=Path(name).name)
            if dest:
                self.session.audit("desktop extract",key)
                extract_new(Path(dest),self.session.items[key]["files"][name])
                self.status.set("Saved a plaintext file outside Vault.")
        bar=ttk.Frame(dialog);bar.pack(pady=6)
        self.button(bar,"Add file ≤ 8 MiB",add)
        self.button(bar,"Export plaintext",export)
        self.button(bar,"Remove",remove)
        refresh()

    def health(self):
        corpus=None
        if messagebox.askyesno("Offline health report","Check against a local SHA1:count breach dataset too?",parent=self.root):
            name=filedialog.askopenfilename(parent=self.root)
            if not name:return
            corpus=Path(name)
        report=vault.exchange.health(self.session.items,corpus)
        lines=[f'{report["checked"]} password entries checked',
               "Local breach list checked" if corpus else "No breach list checked"]
        for key,flags in report["findings"].items():
            lines.append(self.active(key)["title"]+" · "+", ".join(flags))
        self.report("Password health","\n".join(lines))

    def access(self):
        lines=[time.ctime(t)+" · "+op+" · "+key for t,op,key in reversed(self.session.data.get("access",[]))]
        self.report("Local access history","\n".join(lines) or "No recorded disclosures.")

    def import_items(self):
        source=filedialog.askopenfilename(parent=self.root,title="Local Bitwarden JSON or login CSV",
                                          filetypes=[("Bitwarden","*.json"),("Login export","*.csv")])
        if not source:return
        path=Path(source)
        raw=vault.read(path)
        if path.suffix.lower()==".json":
            records,skipped=vault.exchange.bitwarden(raw)
        elif path.suffix.lower()==".csv":
            records=vault.exchange.csv_logins(raw)
            skipped=0
        else:
            raise ValueError()
        if not records:
            self.status.set("No supported active records in the export.")
            return
        from copy import deepcopy
        data=deepcopy(self.session.data)
        count=vault.exchange.merge(data["items"],records)
        if not count:
            self.status.set("No new items to import.")
            return
        summary=(f"Add {count} new items? Skipped {skipped} unsupported or deleted records and "
                 f"{len(records)-count} duplicates. Imports login fields, first URL and Bitwarden secure notes. "
                 "Excludes OTP seeds, passkeys, attachments and history. The plaintext source remains on disk.")
        if messagebox.askyesno("Confirm local import",summary,parent=self.root):
            self.session.save(data)
            self.refresh()
            self.status.set(f"Imported {count} items.")

    def backup(self):
        path=filedialog.asksaveasfilename(parent=self.root,title="Create encrypted backup",defaultextension=".hhv")
        if path:
            vault.write(Path(path),self.session.blob)
            self.status.set("Encrypted backup saved.")

    def biometry(self):
        dialog=self.dialog("Touch ID")
        ttk.Label(dialog,text="Enabling stores this vault password in the device-only macOS Keychain. "
                  "Access requires the current set of enrolled fingerprints. Keep your master password. "
                  "Disable before moving this vault or changing its password outside this app.",
                  wraplength=440).pack(padx=12,pady=8)
        password=self.field("Master password",hidden=True,parent=dialog)
        def apply(enable):
            secret=password.get()
            password.delete(0,"end")
            if self.expired():
                self.close()
                return
            try:
                if enable:
                    vault_biometry.enable(self.session,secret)
                else:
                    vault_biometry.disable(self.session.path.stem)
                    self.session.audit("biometry-disabled","")
            except Exception:
                messagebox.showerror("Touch ID","Could not change Keychain access. Check your password, signing and Touch ID enrollment.",parent=dialog)
                return
            self.status.set("Touch ID enabled." if enable else "Touch ID removed.")
            dialog.destroy()
        ttk.Button(dialog,text="Enable with current password",command=lambda:apply(True)).pack(pady=5)
        ttk.Button(dialog,text="Remove from Keychain",command=lambda:apply(False)).pack(pady=5)

    def rotate(self):
        win=self.dialog("Rotate vault password")
        old=self.field("Current password",hidden=True,parent=win)
        new=self.field("New password",hidden=True,parent=win)
        repeat=self.field("Repeat new password",hidden=True,parent=win)
        def save():
            if len(new.get())<16 or new.get()!=repeat.get():
                self.status.set("Use 16 or more characters and matching passwords.")
                return
            if vault_biometry.available():
                vault.unlock(self.session.blob,old.get())
                vault_biometry.disable(self.session.path.stem)
            self.session.rotate(old.get(),new.get())
            win.destroy()
            self.status.set("Updated password. Existing backups still require their previous passwords.")
        ttk.Button(win,text="Rotate and re-encrypt",command=save).pack(pady=10)


def desktop(name="personal"):
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    class PrivateRoot(tk.Tk):
        def readprofile(self,*args):
            # Do not execute user Tk profiles in the credential process.
            return
    root=PrivateRoot()
    window=Window(root,name)
    signal.signal(signal.SIGTERM,lambda *_:root.after_idle(window.close))
    root.mainloop()


if __name__=="__main__":
    try:desktop()
    except Exception:raise SystemExit("Unable to start HIGHHX Vault.") from None

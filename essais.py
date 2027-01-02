#!/usr/bin/env python3
"""Essais de select-nostr-feed : à lancer après chaque modification.

    python3 essais.py                  tout (le bot puis la page)
    python3 essais.py bot              le bot seulement
    python3 essais.py page             la page seulement
    python3 essais.py page --captures dossier    garde aussi des images de la page

Tout est simulé (flux, relais Nostr, signer distant, GitHub) : rien n'est publié, aucun réglage du dépôt n'est lu ni modifié.
Nécessaires : git et PyYAML pour le bot ; Playwright avec Chromium pour la page.
Chaque ligne affiche OK ou RATÉ ; le premier RATÉ arrête les essais.
"""
import asyncio, base64, hashlib, importlib.util, itertools, json, os, pathlib, re, subprocess as sp, sys, tempfile, time

sys.dont_write_bytecode = True
RACINE = pathlib.Path(__file__).resolve().parent
BOT, PAGE, WORKFLOW = RACINE / "select-nostr-feed.py", RACINE / "index.html", RACINE / ".github/workflows/select-nostr-feed.yml"
ARGS = sys.argv[1:]
CAPTURES = pathlib.Path(ARGS[ARGS.index("--captures") + 1]) if "--captures" in ARGS else None
REUSSIS = 0


def lire(f):
    return pathlib.Path(f).read_text(encoding="utf-8")


def ecrire(f, texte):
    pathlib.Path(f).write_text(texte, encoding="utf-8")


def check(nom, ok, detail=None):
    global REUSSIS
    print(("OK    " if ok else "RATÉ  ") + nom)
    if not ok:
        if detail is not None:
            print("      ", detail)
        sys.exit(1)
    REUSSIS += 1


def capture(pg, nom, **options):
    if CAPTURES:
        CAPTURES.mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(CAPTURES / (nom + ".png")), **options)


def charger_bot():
    spec = importlib.util.spec_from_file_location("bot", BOT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------- Réglages et exemples inventés ----------
REGLAGES = {
    'feeds.txt': '''\
# aucun flux
''',
    'dossiers.txt': '''\

''',
    'filtres.txt': '''\

''',
    'relays.txt': '''\
wss://relay.nostrmap.net
wss://relay.noeudlibre.fr
wss://nos.lol
''',
    'settings.txt': '''\
frequence: 20
intervalle: 10
expiration: 7
''',
}
EXEMPLE = {
    'feeds.txt': '''\
https://un.exemple.fr/rss flux-un categories=non dossier=cryptos
https://deux.exemple.fr/rss flux-deux categories=non dossier=cryptos

https://trois.exemple.fr/rss flux-trois categories=non dossier=medias
https://quatre.exemple.fr/rss flux-quatre categories=non dossier=medias
https://cinq.exemple.fr/rss flux-cinq categories=non dossier=medias
https://six.exemple.fr/rss flux-six categories=non dossier=medias
https://sept.exemple.fr/rss flux-sept categories=non dossier=medias
https://huit.exemple.fr/rss flux-huit categories=non dossier=medias
https://neuf.exemple.fr/rss flux-neuf categories=non dossier=medias
https://dix.exemple.fr/rss flux-dix categories=non dossier=medias
''',
    'dossiers.txt': '''\
cryptos
medias
''',
    'filtres.txt': '''\
# ========== TOUS LES FLUX ==========

# Exclure
url: /vidéo/
url: /sport/
url: /culture/

flux-trois url: /test-test/
flux-quatre url: /test-test/
flux-cinq url: /test-test/
flux-six url: /test-test/
flux-sept url: /test-test/
flux-huit url: /test-test/
flux-neuf url: /test-test/
flux-dix url: /test-test/
''',
}


# ---------- Modules simulés : flux RSS, relais Nostr et signer distant ----------
FAUX_FEEDPARSER = '''\
import json,os,time
class D(dict):
    __getattr__=dict.get
def parse(url,agent=None):
    items=json.load(open(os.environ["FLUX"])).get(url,[])
    return D(entries=[D(id=i["id"],title=i["t"],link=i["l"],tags=[{"term":x} for x in i.get("c",[])],published_parsed=time.gmtime(time.time()-i.get("age",0))) for i in items])
'''
FAUX_WEBSOCKETS = '''\
import asyncio,json,os,importlib.util as iu
D=os.path.dirname(os.environ.get("RECU","x"))
def bot():
    sp=iu.spec_from_file_location('bb',os.environ['BOT']); b=iu.module_from_spec(sp); sp.loader.exec_module(b); return b
B=bot(); SIGNER=77; USER=int(os.environ.get("USERKEY","4242"))
def codes(): 
    f=D+"/signer.json"; return json.load(open(f)) if os.path.exists(f) else {"codes":[],"clients":[],"log":[]}
class C:
    def __init__(s,u): s.u=u; s.q=asyncio.Queue(); s.auth=False
    def __await__(s): return s.__aenter__().__await__()
    async def __aenter__(s):
        m=os.environ.get("MODE_SIGNER","")
        if (s.u.startswith("wss://signer") and m=="panne") or (not s.u.startswith("wss://signer") and os.environ.get("RELAIS")=="ko"): raise OSError("x")
        if s.u.startswith("wss://signer") and m=="auth": s.q.put_nowait(json.dumps(["AUTH","defi"]))
        return s
    async def __aexit__(s,*a): pass
    async def close(s): pass
    def rep(s,o): s.q.put_nowait(json.dumps(o))
    async def send(s,m):
        m=json.loads(m); mode=os.environ.get("MODE_SIGNER","")
        if m[0]=="AUTH": s.auth=B.valid_event(m[1],m[1]["pubkey"]) and ["challenge","defi"] in m[1]["tags"]; return
        if m[0]=="REQ":
            f=D+"/listes.json"
            if 24133 in m[2]["kinds"]: return
            for e in (json.load(open(f)) if os.path.exists(f) else []): s.rep(["EVENT",m[1],e])
            s.rep(["EOSE",m[1]]); return
        ev=m[1]
        if ev["kind"]!=24133:
            s.rep(["OK",ev["id"],True,""]); open(os.environ["RECU"],"a").write(json.dumps([s.u,ev])+"\\n"); return
        if mode=="auth" and not s.auth: s.rep(["OK",ev["id"],False,"auth-required:"]); return
        assert B.valid_event(ev,ev["pubkey"]) and ev["tags"]==[["p",B.pubkey(SIGNER).hex()]]
        conv=B.conversation_key(SIGNER,ev["pubkey"]); r=json.loads(B.nip44_decrypt(ev["content"],conv)); st=codes(); c=ev["pubkey"]; out={"id":r["id"],"result":"","error":""}
        st["log"].append(r["method"])
        if mode=="silence": json.dump(st,open(D+"/signer.json","w")); return
        if r["method"]=="connect":
            if r["params"][1] in st["codes"]: out["error"]="invalid secret"
            else: st["codes"].append(r["params"][1]); st["clients"].append(c); out["result"]="ack"
        elif c not in st["clients"]: out["error"]="unpaired client"
        elif r["method"]=="ping": out["result"]="pong"
        elif r["method"]=="get_public_key": out["result"]=B.pubkey(USER).hex()
        elif r["method"]=="sign_event":
            d=json.loads(r["params"][0])
            if mode=="refus": out["error"]="user rejected"
            else:
                if mode=="modifie": d["content"]+=" pub"
                out["result"]=json.dumps(B.make_event(USER,d["content"],d["tags"],d["created_at"]))
        json.dump(st,open(D+"/signer.json","w"))
        faux=dict(id="x",kind=24133,pubkey=B.pubkey(5).hex(),tags=[],content="zz",created_at=1,sig="00")
        s.rep(["EVENT","bunker",faux])
        import time
        if mode=="accord": s.rep(["EVENT","bunker",B.make_event(SIGNER,B.nip44_encrypt(json.dumps({"id":r["id"],"result":"auth_url","error":"https://x"}),conv),[["p",c]],int(time.time()),kind=24133)]); return
        s.rep(["EVENT","bunker",B.make_event(SIGNER,B.nip44_encrypt(json.dumps(out),conv),[["p",c]],int(time.time()),kind=24133)])
    async def recv(s): return await s.q.get()
def connect(u,**k): return C(u)
'''


# ---------- Essais du bot : les vraies étapes du workflow, sur un dépôt git temporaire ----------
def essais_bot(T):
    import yaml
    def sh(c,cwd=None,env=None,ok=True):
        r=sp.run(['bash','-e','-c',c],cwd=cwd,env=env,capture_output=True,text=True)
        if ok and r.returncode: print(r.stdout,r.stderr); raise SystemExit('RATÉ : '+c[:80])
        return r
    sh(f'git init -q --bare -b main {T}/o.git; git clone -q {T}/o.git {T}/main 2>/dev/null')
    G='-c user.name=x -c user.email=x@x'
    def setmain(**f):
        for n,c in {**REGLAGES,'select-nostr-feed.py':lire(BOT)}.items():
            if not os.path.exists(f'{T}/main/{n}'): ecrire(f'{T}/main/{n}',c)
        for n,c in f.items(): open(f'{T}/main/'+n.replace('_','.'),'w').write(c)
        sh(f'git add -A; git {G} commit -qm m; git push -q origin main',f'{T}/main')
    wf=yaml.safe_load(open(WORKFLOW,encoding='utf-8'))['jobs']
    step=lambda j,n:next(s['run'] for s in wf[j]['steps'] if s.get('name')==n)
    N=itertools.count(1)
    BK='bunker://%s?relay=wss%%3A%%2F%%2Fsigner.ex&secret=%s'
    def job(name,cmd,hook=None,**e):
        R=f'{T}/temp/{next(N)}'; os.makedirs(R)
        env={**os.environ,'PYTHONPATH':T+'/faux','RUNNER_TEMP':R,'GITHUB_ENV':R+'/env','GITHUB_OUTPUT':R+'/out','FLUX':T+'/flux.json','NO_COLOR':'1','HOME':R,'PYTHONDONTWRITEBYTECODE':'1','ATTENTE_BUNKER':'4','BUNKER_PRESENT':'true',**e}
        sh(f'git clone -q --depth=1 file://{T}/o.git {R}/w',env=env)
        sh(step(name,'Récupérer la mémoire'),R+'/w',env); env['ETAT_DIR']=R+'/etat'
        r=sh('python3 select-nostr-feed.py '+cmd,R+'/w',env)
        if hook: hook()
        sh(step(name,'Enregistrer la mémoire').replace('sleep 3','sleep 0'),R+'/w',env)
        out=dict(l.strip().split('=',1) for l in open(R+'/out')) if os.path.exists(R+'/out') else {}
        assert 'codeSecret' not in r.stdout+r.stderr
        return r.stdout,out.get('a_faire')=='oui'
    def etat(n): return json.loads(sh(f'git --git-dir={T}/o.git show etat:{n}').stdout)
    arts=lambda:etat('attente.json')['articles']; st=lambda:[x['statut'] for x in arts()]; lien=lambda:etat('state.json')['_bunker']
    K=itertools.count(1)
    def choix(*c):
        k=next(K); d=f'{T}/temp/c{k}'
        sh(f'git clone -q -b etat {T}/o.git {d}; mkdir -p {d}/choix')
        json.dump({'t':int(time.time())-1000+k,'choix':list(c)},open(f'{d}/choix/{1000+k}-a.json','w'))
        sh(f'git add -A; git {G} commit -qm c; git push -q origin etat',d)
    U='https://ex.fr/rss'; V='https://autre.fr/rss'
    def flux(n,plus=(),**k):
        json.dump({U:[{'id':f'i{i}','t':f'Titre {i}','l':f'https://ex.fr/été/{i}?utm_source=x','c':['Proche-Orient'],'age':(n-i)*60} for i in range(n)][::-1]+list(plus),**k},open(T+'/flux.json','w'))
    recu=lambda:[json.loads(l) for l in open(T+'/recu')] if os.path.exists(T+'/recu') else []
    notes=lambda:[e for u,e in recu() if e['kind']==1 and u=='wss://nos.lol']
    b=charger_bot()
    URL=BK%(b.pubkey(77).hex(),'codeSecret123'); USER=4242; UP=b.pubkey(USER).hex()
    pub=lambda extra='',**e: job('publier','--publier '+extra,**{'BUNKER_URL':URL,**e})[0]
    def listes(*l): json.dump(l,open(T+'/listes.json','w'))
    liste=lambda t,tags,sk=USER:b.make_event(sk,'',tags,t,kind=10002)
    S='frequence: 20\nintervalle: %s\nexpiration: 7\nclient: Mon Bot\n'
    setmain(); flux(3)
    o,go=job('collecter','--collecter --planifie',BUNKER_PRESENT='false'); check('dépôt neuf : ne plante pas, secret manquant signalé',not go and lien()['etat']=='manquant')
    setmain(**{'feeds_txt':U+' sport ⚽ #Foot\n'+V+' ciné\n'.replace('é','e'),'filtres_txt':'titre: pub\nsport titre: Titre 5\n','settings_txt':S%10})
    o,go=job('collecter','--collecter'); check('nouveau flux : mémorisé, liaison à vérifier',arts()==[] and go)
    pub(MODE_SIGNER='silence'); check('téléphone injoignable : signalé',lien()['etat']=='silence')
    pub(MODE_SIGNER='panne'); check('relais du signer en panne : signalé',lien()['etat']=='injoignable')
    pub(BUNKER_URL='bunker://abc'); check('mauvaise adresse : signalée',lien()['etat']=='adresse')
    pub(MODE_SIGNER='auth'); check('liaison établie, y compris si le relais demande une identification',lien()['etat']=='ok' and lien()['compte']==UP and etat('state.json')['_npub'].startswith('npub1'))
    check('compte sans liste de relais : alerte',etat('state.json')['_relais']['etat']=='absente' and recu()==[])
    L2=liste(2000,[['r','wss://nos.lol/'],['r','wss://ecrit.ex','write'],['r','wss://lecture.ex','read']]); faux=dict(liste(9000,[['r','wss://pirate.ex']],12345),pubkey=UP)
    listes(liste(1000,[['r','wss://vieux.ex']]),faux,L2); pub('--connexion'); check('liste de relais lue, fausse liste rejetée',etat('state.json')['_relais']['relais']==['wss://nos.lol','wss://ecrit.ex'])
    signataire=lambda:json.load(open(T+'/signer.json')); check('code utilisé une seule fois, liaison réutilisée',signataire()['log'].count('connect')==2 and signataire()['log'][-1]=='ping')
    flux(8,plus=[{'id':'d','t':'Autre titre','l':'https://ex.fr/été/7'},{'id':'p','t':'Une PUB','l':'https://ex.fr/p'}],**{V:[{'id':'z','t':'Vieux','l':'https://autre.fr/0'}]})
    o,go=job('collecter','--collecter'); a=arts(); check('filtres par flux et communs, doublon',len(a)==4 and not go and len(etat('exclus.json')[U])==3)
    flux(8,**{V:[{'id':'z','t':'Vieux','l':'https://autre.fr/0'},{'id':'y','t':'Titre 5','l':'https://autre.fr/1'},{'id':'x','t':'Repris','l':'https://ex.fr/été/7'}]})
    job('collecter','--collecter'); a=arts(); check('le filtre de « sport » ne touche pas « cine », doublon entre flux',[x['nom'] for x in a]==['sport']*4+['cine'] and a[4]['titre']=='Titre 5')
    ids=[x['id'] for x in a]; check('rien publié sans validation',notes()==[] and 'sign_event' not in signataire()['log'])
    choix({'id':ids[0],'action':'valider','note':'Mon avis « été » 🎉 #Perso\n\nhttps://ex.fr/a#ancre.'},{'id':ids[1],'action':'valider'},{'id':ids[2],'action':'ecarter'},{'id':ids[3],'action':'valider','note':'  '})
    o,go=job('collecter','--collecter --sans-lecture',hook=lambda:choix({'id':ids[1],'action':'remettre'})); check('choix appliqués, note vide refusée',st()==['valide','valide','ecarte','attente','attente'] and go)
    pub(MODE_SIGNER='refus'); check('refus du signer : note gardée',st()[0]=='valide' and lien()['etat']=='refus' and lien()['message']=='user rejected' and notes()==[])
    o,go=job('collecter','--collecter --planifie'); check('après un refus : pas de relance avant une heure',not go)
    o,go=job('collecter','--collecter --sans-lecture'); check('… sauf si tu envoies de nouveaux choix',go)
    pub(MODE_SIGNER='modifie'); check('texte modifié par le signataire : rien publié',notes()==[] and lien()['etat']=='refus')
    o=pub(MODE_SIGNER='accord'); check('accord en attente : signalé',lien()['etat']=='silence' and 'accord' in lien()['message'])
    pub(); n=notes(); check('note publiée avec ton texte, signée par ton compte',len(n)==1 and n[0]['content'].startswith('Mon avis « été » 🎉') and n[0]['pubkey']==UP and b.valid_event(n[0],UP))
    check('rien d\'autre que le texte validé n\'est publié, aperçu compris',n[0]['content']=='Mon avis « été » 🎉 #Perso\n\nhttps://ex.fr/a#ancre.' and 'apercu' not in json.dumps(n[0]) and 'resume' not in json.dumps(n[0]) and set(n[0])=={'id','pubkey','created_at','kind','tags','content','sig'}); check('tags calculés',n[0]['tags']==[['r','https://ex.fr/a#ancre'],['t','perso'],['client','Mon Bot']])
    check('mention client gardée avec la note',arts()[0]['client']=='Mon Bot'); check('retrait de dernière minute respecté',st()==['publie','attente','ecarte','attente','attente'])
    choix({'id':ids[1],'action':'valider'},{'id':ids[4],'action':'valider'},{'id':ids[0],'action':'ecarter'})
    o,go=job('collecter','--collecter --sans-lecture'); check('intervalle respecté',not go and st()[0]=='publie')
    setmain(settings_txt=S%0); job('collecter','--collecter --sans-lecture'); pub(RELAIS='ko'); check('relais du compte en panne : reste en file',st().count('valide')==2 and arts()[1]['echecs']==1)
    pub(); check('intervalle 0 : toutes publiées',len(notes())==3); pub(); check('aucune republication',len(notes())==3)
    check('envois uniquement sur les relais du compte, notes seulement',{u for u,e in recu()}=={'wss://nos.lol','wss://ecrit.ex'} and {e['kind'] for u,e in recu()}=={1})
    check('activité par flux',sum(x['notes'] for x in etat('state.json')['_activite'][V]['jours'].values())==1)
    setmain(feeds_txt=U+' foot ⚽ #Foot\n'); flux(9); job('collecter','--collecter'); check('flux renommé : mémoire gardée ; flux retiré : oublié',st().count('attente')==2 and list(etat('state.json')['_vus'])==[U])
    NEW=BK%(b.pubkey(77).hex(),'codeSecret999'); s0=json.loads(json.dumps(etat('state.json')))
    pub('--connexion',BUNKER_URL=NEW); check('nouvelle adresse du signer : nouvelle liaison',lien()['etat']=='ok' and signataire()['log'].count('connect')==3 and lien()['client']!=s0['_bunker']['client'])
    # mémoire perdue après appairage : le code a déjà servi mais la liaison existe
    async def again():
        x=b.Bunker(NEW); await x.open(); return await x.pair({})
    b.Bunker.REPONSE=4; check('code déjà utilisé mais liaison valable : reprise',asyncio.run(again())==UP)
    setmain(**{'feeds_txt':U+' foot ⚽ #Foot dossier=société\n','dossiers_txt':'société #Actu #foot\n'}); flux(10); job('collecter','--collecter'); check('hashtags du dossier ajoutés, sans doublon',arts()[-1]['note'].endswith(arts()[-1]['lien']+'\n#Actu #foot #ProcheOrient') and arts()[-1]['dossier']=='société')
    setmain(**{'feeds_txt':U+' foot ⚽ #Foot dossier=société\n','dossiers_txt':'société #Nouveau\n'}); _avant=[(x['id'],x['statut'],x['note']) for x in arts()]; job('collecter','--collecter --sans-lecture'); _ap={x['id']:x for x in arts()}
    check('hashtags du dossier changés : article à valider mis à jour',arts()[-1]['note'].endswith(arts()[-1]['lien']+'\n#Nouveau #Foot #ProcheOrient') and all(_ap[i]['note']==n for i,st_,n in _avant if st_!='attente' and i in _ap))
    _f=pathlib.Path(T+'/attente_essai.json'); L='https://ex.fr/z'
    _f.write_text(json.dumps({'articles':[{'id':'1','statut':'attente','lien':L,'note':'T\n\n'+L+'\n\n#a #b'},{'id':'2','statut':'valide','lien':L,'note':'T\n\n'+L+'\n\n#a','texte':'Moi\n\n'+L+'\n\n#a'},{'id':'3','statut':'publie','lien':L,'note':'T\n\n'+L+'\n\n#a'},{'id':'4','statut':'attente','lien':L,'note':'T\n\n'+L}]}))
    _q=b.QUEUE_FILE; b.QUEUE_FILE=_f; r=b.load_queue(); b.QUEUE_FILE=_q
    check('anciennes notes : ligne vide retirée, texte personnel et notes publiées intacts',r[0]['note']=='T\n\n'+L+'\n#a #b' and r[1]['note']=='T\n\n'+L+'\n#a' and r[1]['texte']=='Moi\n\n'+L+'\n\n#a' and r[2]['note'].endswith('\n\n#a') and r[3]['note']=='T\n\n'+L)
    _g={'n':[{'url':'u','hashtags':['Dos','flux'],'categories':True}]}; _a=lambda **k:{'statut':'attente','flux':'u','lien':L,'note':'T #titre\n\n'+L+'\n#vieux #x','categories':['Cat','FLUX'],**k}
    r=[_a(),_a(statut='valide'),_a(texte='moi'),_a(flux='parti'),_a(note='T\n\n'+L),_a(note='T\n\n'+L+'\nmon mot #x')]; _s=_a(); del _s['categories']; r.append(_s); _c=json.loads(json.dumps(r)); b.refresh_hashtags(r,_g)
    check('mise à jour des hashtags : seulement les notes à valider non modifiées',r[0]['note']=='T #titre\n\n'+L+'\n#Dos #flux #Cat' and r[4]['note']=='T\n\n'+L+'\n#Dos #flux #Cat' and [r[i] for i in(1,2,3,5,6)]==[_c[i] for i in(1,2,3,5,6)])
    _g['n'][0].update(hashtags=[],categories=False); b.refresh_hashtags(r,_g); check('hashtags retirés : la note finit au lien',r[0]['note']=='T #titre\n\n'+L and r[6]['note']=='T #titre\n\n'+L)
    _fd={'emoji':'','hashtags':['x'],'categories':False}; check('format de la note',b.format_note({'title':'T','link':L},_fd)=='T\n\n'+L+'\n#x' and b.format_note({'title':'T'},_fd)=='T\n\n#x')
    setmain(dossiers_txt='société #Actu pause\n'); flux(12); k=len(arts()); job('collecter','--collecter'); check('dossier en pause : rien de lu',len(arts())==k)
    setmain(dossiers_txt='société #Actu\n'); job('collecter','--collecter'); check('reprise : articles de la pause non proposés',len(arts())==k); flux(13); job('collecter','--collecter'); check('puis lecture normale',len(arts())==k+1)
    now=int(time.time()); q=lambda:[dict(id=str(i),date=1,statut=s,depuis=now-j*86400) for i,(s,j) in enumerate([('attente',6),('attente',8),('valide',30),('publie',8),('ecarte',3)])]
    check('expiration à 7 jours',[x['statut'] for x in b.tidy_queue(q(),{'expiration':7},now)]==['attente','ecarte','valide','ecarte']); check('sans limite',b.tidy_queue(q(),{'expiration':0},now)[1]['statut']=='attente')
    x=sp.run(['python3','select-nostr-feed.py','--analyse'],cwd=T+'/main',env={**os.environ,'PYTHONPATH':T+'/faux','FLUX':T+'/flux.json','PYTHONDONTWRITEBYTECODE':'1'},capture_output=True,text=True); check('test des flux et des filtres',x.returncode==0 and 'Titre' in x.stdout)


# ---------- Essais de la page : dans un vrai navigateur, avec un faux GitHub ----------
def essais_page():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Essais de la page impossibles : Playwright est absent.")
    b = charger_bot()
    moi=b.pubkey(4242).hex()
    NOMS=[(101,'Camille Exemple','camille',1),(102,'Le Phare','lephare',1),(103,'Camille Dupré','camilled',0),(104,'Atelier Modèle','atelier',1),(105,'Camille Exemple','copie',0)]
    GENS=[dict(k=b.pubkey(i).hex(),n=n,a=a,s=s,npub=b.bech32_encode('npub',b.pubkey(i))) for i,n,a,s in NOMS]
    JS='''// faux relais : comptes inventés
window.WebSocket = class {
  constructor() { this.t = setTimeout(() => this.onopen && this.onopen(), 60); }
  send(raw) {
    const [, id, f] = JSON.parse(raw), G = %s, out = [];
    const prof = (g) => ({ kind: 0, pubkey: g.k, created_at: 5, tags: [], content: JSON.stringify({ display_name: g.n, name: g.a, nip05: g.a + "@exemple.fr" }) });
    if (f.kinds[0] === 3) out.push({ kind: 3, pubkey: "%s", created_at: 9, tags: G.filter((g) => g.s).map((g) => ["p", g.k]), content: "" });
    else if (f.search) out.push(...G.filter((g) => (g.n + g.a).toLowerCase().includes(f.search)).map(prof));
    else out.push(...G.filter((g) => (f.authors || []).includes(g.k)).map(prof));
    setTimeout(() => { for (const ev of out) if (this.onmessage) this.onmessage({ data: JSON.stringify(["EVENT", id, ev]) }); if (this.onmessage) this.onmessage({ data: JSON.stringify(["EOSE", id]) }); }, 250);
  }
  close() {}
};
'''%(json.dumps(GENS,ensure_ascii=False),moi)
    MOI=b.bech32_encode('npub',b.pubkey(4242))
    now=int(time.time())
    def art(i,st='attente',**k):
        return dict(dict(id=f'id{i}',nom='vieux-nom' if i%2 else 'sciences',flux='https://ex.fr/rss' if i%2 else 'https://ex.fr/rss2',titre=k.pop('titre',f'Article numéro {i} avec un titre assez long pour passer sur deux lignes'),lien=f'https://www.exemple.fr/article-{i}',apercu={'image':'https://img.test/a.svg' if i%3 else 'javascript:x','resume':'<b>Un résumé</b> de l\'article.'},date=now-i*600,**({} if 'note' in k else dict(note=f'📰 Article numéro {i}\n\nhttps://www.exemple.fr/article-{i}\n\n#culture')),statut=st,depuis=now-i*600),**k)
    arts=[art(i) for i in range(1,41)]+[art(41,'valide'),art(42,'valide',texte='Mon texte à moi\n\n#perso'),art(43,'publie'),art(44,'ecarte',motif='expire'),art(45,titre='x',note='<img src=x onerror=alert(1)> javascript:alert(1)',lien='javascript:alert(1)')]
    main={'relays.txt':REGLAGES['relays.txt'],'settings.txt':REGLAGES['settings.txt']}
    main['feeds.txt']='https://ex.fr/rss culture 📰 #culture dossier=société\nhttps://ex.fr/rss2 sciences dossier=tech\n'
    main['dossiers.txt']='société #actu\ntech\n'; main['filtres.txt']='url: /video/\nculture titre: concours\nfantome titre: x\n'
    sha=lambda s:hashlib.sha1(s.encode()).hexdigest()
    G={'etat':{'attente.json':json.dumps({'articles':arts}),'state.json':json.dumps({'_bunker':{'etat':'ok','t':now},'_npub':MOI,'_relais':{'etat':'ok','relais':['wss://nos.lol','wss://relay.exemple.fr'],'date':1},'_envoi':{'t':now,'total':2,'echec':['wss://nos.lol']},'_activite':{'https://ex.fr/rss':{'derniere':now,'jours':{time.strftime('%Y-%m-%d'):{'notes':2,'retenus':3,'exclus':1,'doublons':0,'max':0}},'lancement':{'t':now,'flux_erreur':[],'nouveaux_flux':[]}}}}),'exclus.json':json.dumps({'https://ex.fr/rss':[{'t':now,'titre':'Grand concours','lien':'https://ex.fr/c','motif':'filtre','regle':'culture titre: concours'}]})},'main':main}
    heads={'etat':'e0','main':'m0'}; trees={}; blobs={}; commits={}; log=[]; SECRETS=[{'name':'BUNKER_URL'}]; fail={'patch':1,'absent':False}
    def handler(route):
        r=route.request; u=r.url.split('api.github.com')[1]; m=r.method; path=u.split('?')[0].replace('/repos/o/select-nostr-feed','')
        def ok(b,s=200): route.fulfill(status=s,content_type='application/json',headers={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'*','Access-Control-Allow-Methods':'*'},body=json.dumps(b))
        if m=='OPTIONS': return ok({})
        if m!='GET': log.append((m,path,r.post_data))
        if path=='': return ok({'default_branch':'main'})
        if path=='/actions/secrets': return ok({'secrets':SECRETS})
        if 'dispatches' in path: return ok({})
        if path.endswith('/runs'): return ok({'workflow_runs':[]})
        if path.startswith('/contents/'):
            n=path[10:]; b='etat' if 'ref=etat' in u else 'main'
            if n not in G[b]: return ok({'message':'nf'},404)
            if b=='etat': return ok(json.loads(G[b][n]))
            return ok({'sha':sha(G[b][n]),'content':base64.b64encode(G[b][n].encode()).decode()})
        x=re.match(r'/git/refs?/heads/(\w+)$',path)
        if x:
            b=x[1]
            if m=='PATCH':
                if fail['patch'] and b=='etat': fail['patch']-=1; return ok({'message':'not ff'},422)
                c=commits[json.loads(r.post_data)['sha']]; G[b]=c; heads[b]=json.loads(r.post_data)['sha']; return ok({})
            if b=='etat' and fail['absent']: return ok({'message':'nf'},404)
            return ok({'object':{'sha':heads[b]}})
        b=lambda h:next(k for k,v in heads.items() if v==h)
        if path.startswith('/git/commits/'): return ok({'tree':{'sha':'t-'+b(path[13:])}})
        if path.startswith('/git/trees/'):
            k=path[11:]; k=k[2:] if k.startswith('t-') else b(k)
            for n,c in G[k].items(): blobs[sha(c)]=c
            return ok({'tree':[{'path':n,'sha':sha(c),'type':'blob'} for n,c in G[k].items()]})
        if path.startswith('/git/blobs/'): return ok(json.loads(blobs[path[11:]]))
        if path=='/git/trees':
            d=json.loads(r.post_data); base=dict(G[d['base_tree'][2:]]); base.update({t['path']:t['content'] for t in d['tree']}); k='T%d'%len(trees); trees[k]=base
            return ok({'sha':k,'tree':[{'path':n,'sha':sha(c)} for n,c in base.items()]})
        if path=='/git/commits': k='C%d'%len(commits); commits[k]=trees[json.loads(r.post_data)['tree']]; return ok({'sha':k})
        ok({'message':'?'},500)
    with sync_playwright() as p:
        br=p.chromium.launch(); cx=br.new_context(viewport={'width':390,'height':844},device_scale_factor=2,has_touch=True,is_mobile=True,locale='fr-FR',timezone_id='Europe/Paris'); pg=cx.new_page(); errs=[]; pg.add_init_script(JS)
        pg.on('pageerror',lambda e:errs.append(str(e))); pg.on('dialog',lambda d:(errs.append('ALERTE') if d.type=='alert' else None,d.accept()))
        pg.route('https://api.github.com/**',handler); pg.route('https://img.test/**',lambda r:r.fulfill(content_type='image/svg+xml',body='<svg xmlns="http://www.w3.org/2000/svg" width="600" height="314"><rect width="600" height="314" fill="#357"/></svg>')); pg.route('https://page.test/**',lambda r:r.fulfill(content_type='text/html',body=lire(PAGE)))
        pg.goto('https://page.test/'); check('sans jeton : écran de connexion',pg.is_visible('#in-token') and not pg.is_visible('#vswitch'))
        pg.fill('#in-repo','o/select-nostr-feed'); pg.fill('#in-token','x'); pg.click('#btn-connect'); pg.wait_for_selector('.art')
        check('ouverture sur À valider (41)',pg.inner_text('[data-atab=attente]')=='À valider (41)' and pg.inner_text('#page-title')=='Publications')
        check('espacement au-dessus du titre du bot',pg.evaluate("document.querySelector('.topline > span').getBoundingClientRect().top + scrollY")>=40)
        check('30 cartes puis suite',pg.locator('.art').count()==30); capture(pg,'p1')
        pg.click('text=Afficher la suite'); check('suite affichée',pg.locator('.art').count()==41)
        check('lien javascript: jamais cliquable',pg.locator('a[href^="javascript"]').count()==0 and 'onerror' in pg.inner_text('#articles') and pg.locator('[data-id=id45] img').count()==0 and pg.locator('[data-id=id45] .lcard').count()==0)
        pg.click('[data-id=id1] .abtns button:has-text("Valider")'); pg.click('[data-id=id2] .abtns button:has-text("Écarter")'); pg.click('[data-id=id3] .abtns button:has-text("Modifier")')
        pg.fill('#note-text','Très bon article\n\nhttps://www.exemple.fr/article-3 #lecture'); capture(pg,'p2'); pg.click('#note-ok')
        check('aperçu enrichi : image, site, titre, résumé',pg.locator('[data-id=id1] .lcard img').count()==1 and 'Article numéro 1 avec' in pg.inner_text('[data-id=id1] .lcard') and '<b>Un résumé</b>' in pg.inner_text('[data-id=id1] .lcard') and pg.locator('[data-id=id6] .lcard img').count()==0)
        check('aperçu juste sous le lien, avant les hashtags',pg.evaluate("(()=>{const c=document.querySelector('[data-id=id1] .lcard');return c.previousSibling.href===c.href&&c.nextSibling.textContent.trim()===''&&c.nextElementSibling.className==='h'})()"))
        check('sans avatar, nom ni « via »',pg.locator('.art .mini').count()==0 and 'via' not in pg.inner_text('[data-id=id1]'))
        pg.click('[data-id=id4] .abtns button:has-text("Modifier")'); pg.fill('#note-text','Merci  pour ce travail'); pg.evaluate("document.querySelector('#note-text').setSelectionRange(6,6)"); pg.click('#note-mention'); pg.wait_for_timeout(900)
        pg.fill('#m-q','camille'); pg.wait_for_timeout(1300); r=pg.locator('#m-list .person'); check('recherche : comptes suivis d\'abord',r.count()==3 and 'suivi' in r.nth(0).inner_text() and 'Exemple' in r.nth(0).inner_text() and 'suivi' not in r.nth(1).inner_text()); capture(pg,'m1')
        r.nth(0).click(); check('mention insérée au bon endroit',pg.input_value('#note-text')=='Merci @Camille Exemple pour ce travail'); check('mention annoncée','Camille Exemple (npub1' in pg.inner_text('#note-mentions')); capture(pg,'m2')
        pg.evaluate("(()=>{const t=document.querySelector('#note-text');t.setSelectionRange(t.value.length,t.value.length)})()"); pg.click('#note-mention'); pg.fill('#m-q',GENS[4]['npub']); pg.wait_for_timeout(700); pg.click('#m-list .person'); check('homonyme distingué','@Camille Exemple·'+GENS[4]['npub'][-4:] in pg.input_value('#note-text'))
        pg.click('#note-mention'); pg.fill('#m-q',GENS[1]['npub'][:-1]+('q' if GENS[1]['npub'][-1]!='q' else 'p')); pg.wait_for_timeout(200); check('npub fausse refusée','erreur' in pg.inner_text('#m-list')); pg.fill('#m-q','zzzzz'); pg.wait_for_timeout(1100); check('aucun résultat','Aucun compte' in pg.inner_text('#m-list')); pg.click('#note-mention')
        pg.evaluate("n=>{const t=document.querySelector('#note-text');t.value+=' et '+n;t.dispatchEvent(new Event('input'))}",GENS[1]['npub']); pg.click('#note-ok')
        t=pg.evaluate("choices.id4.note"); check('note enregistrée avec les bons codes',t.count('nostr:npub1')==3 and all('nostr:'+GENS[k]['npub'] in t for k in(0,1,4)) and '@' not in t); check('mentions lisibles sur la carte','@Camille Exemple' in pg.inner_text('[data-id=id4]') and '@Le Phare' in pg.inner_text('[data-id=id4]'))
        pg.click('[data-id=id4] .abtns button')
        check('barre de choix',pg.inner_text('#choicebar-text')=='2 validées, 1 écartée'); pg.evaluate('scrollTo(0,0)'); capture(pg,'p3')
        pg.click('[data-id=id2] .abtns button:has-text("Annuler")'); check('annuler un choix',pg.inner_text('#choicebar-text')=='2 validées')
        pg.click('[data-id=id2] .abtns button:has-text("Écarter")')
        pg.reload(); pg.wait_for_selector('.art'); check('choix gardés après rechargement',pg.inner_text('#choicebar-text')=='2 validées, 1 écartée')
        pg.click('#btn-send'); pg.wait_for_selector('.bubble.ok')
        f=[json.loads(c) for n,c in G['etat'].items() if n.startswith('choix/')]
        check('envoi malgré un conflit, un seul fichier',len(f)==1 and len(f[0]['choix'])==3 and [c.get('note','')[:4] for c in f[0]['choix'] if c['id']=='id3']==['Très'])
        check('publication demandée',any('dispatches' in l[1] and '"publication"' in l[2] for l in log))
        check('compteurs à jour',pg.inner_text('[data-atab=attente]')=='À valider (38)' and pg.inner_text('[data-atab=valide]')=='Validées (4)' and not pg.is_visible('#choicebar'))
        pg.reload(); pg.wait_for_selector('.art'); check('choix non encore traités : toujours pris en compte',pg.inner_text('[data-atab=valide]')=='Validées (4)')
        pg.click('[data-atab=valide]'); check('publiées listées','Publiée' in pg.inner_text('#articles') and 'En file' in pg.inner_text('#articles')); capture(pg,'p4')
        check('pas d\'aperçu du lien dans Validées',pg.locator('#articles .lcard').count()==0 and pg.locator('#articles .txt a').count()>=1)
        check('même carte partout, note complète',pg.locator('#articles > .art').count()==5 and pg.locator('#articles .art .anote .txt').count()==5 and 'Très bon article' in pg.inner_text('[data-id=id3] .txt') and pg.locator('[data-id=id3] .txt a:not(.lcard)').count()==1 and pg.inner_text('[data-id=id3] .txt .h')=='#lecture' and pg.locator('[data-id=id43] button').count()==0)
        pg.click('[data-atab=ecarte]'); check('ni dans Écartées',pg.locator('#articles .art').count()>=1 and pg.locator('#articles .lcard').count()==0); check('écartées avec motif','Restée sans réponse' in pg.inner_text('#articles') and 'Écartée par toi' in pg.inner_text('#articles'))
        pg.select_option('#a-group','g:tech'); check('filtre par dossier',pg.locator('.art').count()==2 and pg.inner_text('.art >> nth=0 >> .asrc').split()==['tech','sciences']); pg.select_option('#a-group','f:culture'); check('filtre par flux',pg.locator('.art').count()==0)
        pg.click('#sw-admin'); check('administration : 3 onglets, ouverte sur Flux',pg.locator('.tab[data-tab]:visible').count()==3 and pg.is_visible('#tab-flux'))
        check('une carte par dossier',pg.locator('#accounts > .card').count()==2 and 'fantome' in pg.inner_text('#communs') and pg.evaluate("document.querySelector('#communs').getBoundingClientRect().bottom<=document.querySelector('#accounts').getBoundingClientRect().top") and '1 flux RSS\n#actu' in pg.inner_text('[data-theme=société]') and 'Aucun hashtag pour ce dossier' in pg.inner_text('[data-theme=tech]'))
        pg.click('[data-feed=culture]'); check('filtres : communs puis propres, repliés',pg.evaluate("[...document.querySelectorAll('.fbody details')].map(d=>d.firstChild.textContent.split(' (')[0]+d.open).join()")=='Filtres communsfalse,Filtres propresfalse'); pg.click('.propres summary'); pg.wait_for_timeout(100); check('flux déplié : réglages et filtres','concours' in pg.inner_text('#accounts') and 'ex.fr/rss' in pg.inner_text('#accounts')); capture(pg,'p5',full_page=True)
        pg.click('text=+ Ajouter un filtre pour ce flux'); pg.fill('#f-ftexte','sport'); pg.click('#btn-ok'); check('filtre ajouté au flux','sport' in pg.inner_text('#accounts'))
        pg.click('text=Modifier ce flux'); check('formulaire rempli',pg.input_value('#f-account')=='culture' and pg.input_value('#f-group')=='société'); capture(pg,'p9')
        pg.fill('#f-account','sciences'); pg.click('#btn-ok'); check('nom en double refusé','déjà ce nom' in pg.inner_text('#form-error'))
        pg.fill('#f-account','arts'); pg.click('#btn-ok'); check('renommer garde les filtres','arts' in pg.inner_text('#accounts') and 'sport' in pg.inner_text('#accounts'))
        pg.click('#btn-new-group'); pg.fill('#f-gname','deux mots'); pg.click('#btn-ok'); check('nom de dossier invalide refusé','un seul mot' in pg.inner_text('#form-error'))
        pg.fill('#f-gname','Tech'); pg.click('#btn-ok'); check('dossier en double refusé','existe déjà' in pg.inner_text('#form-error'))
        pg.fill('#f-gname','politique'); pg.fill('#f-gtags','#politique actu'); capture(pg,'p10'); pg.click('#btn-ok'); check('dossier créé, vide','Aucun flux RSS\n#politique #actu' in pg.inner_text('[data-theme=politique]'))
        pg.click('[data-theme=politique] >> text=+ Ajouter un flux'); check('dossier présélectionné',pg.input_value('#f-group')=='politique'); pg.fill('#f-account','neuf'); pg.fill('#f-url','https://ex.fr/rss'); pg.click('#btn-ok'); check('adresse en double refusée','déjà dans la liste' in pg.inner_text('#form-error'))
        pg.fill('#f-url','https://neuf.fr/rss'); pg.check('#f-acc-incl'); pg.click('#btn-ok'); check('flux ajouté au dossier','neuf' in pg.inner_text('[data-theme=politique]') and 'inclusion' in pg.inner_text('[data-theme=politique]'))
        pg.click('[aria-label="Modifier le dossier tech"]'); pg.fill('#f-gname','techno'); pg.check('#f-gpause'); pg.click('#btn-ok'); check('dossier renommé et en pause','sciences' in pg.inner_text('[data-theme=techno]') and 'en pause' in pg.inner_text('[data-theme=techno]'))
        pg.click('#btn-save'); pg.wait_for_selector('.bubble.ok >> text=Enregistré'); m=G['main']
        check('fichiers enregistrés','https://ex.fr/rss arts 📰 #culture dossier=société' in m['feeds.txt'] and 'neuf dossier=politique' in m['feeds.txt'] and 'sciences dossier=techno' in m['feeds.txt'] and 'société #actu\ntechno pause\npolitique #politique #actu\n' in m['dossiers.txt'] and 'arts titre: concours' in m['filtres.txt'] and 'arts url: sport' in m['filtres.txt'] and 'neuf inclusion: oui' in m['filtres.txt'])
        pg.click('#btn-reorder'); pg.click('[aria-label="Monter politique"]'); capture(pg,'p11',full_page=True); pg.click('#btn-reorder'); check('réorganiser les dossiers',[x.split('\n')[0] for x in pg.locator('#accounts .name').all_inner_texts()][1]=='politique')
        pg.click('[data-theme=politique] >> text=Modifier ce flux'); pg.select_option('#f-group','société'); pg.click('#btn-ok'); check('déplacer un flux','neuf' in pg.inner_text('[data-theme=société]'))
        pg.click('#btn-reorder'); pg.click('[aria-label="Monter neuf"]'); pg.click('#btn-reorder'); check('réorganiser les flux',pg.inner_text('[data-theme=société] [data-feed] >> nth=0').startswith('neuf'))
        pg.click('[aria-label="Modifier le dossier société"]'); pg.click('#btn-delete'); check('dossier supprimé : flux gardés','neuf' in pg.inner_text('[data-theme=""]') and 'arts' in pg.inner_text('[data-theme=""]'))
        pg.click('[data-theme=""] >> text=Modifier ce flux >> nth=0'); pg.click('#btn-delete'); check('supprimer un flux','neuf' not in pg.inner_text('#tab-flux'))
        pg.click('#btn-discard'); check('tout annuler','société' in pg.inner_text('#accounts') and 'neuf' in pg.inner_text('#accounts') and not pg.is_visible('#savebar'))
        pg.click('#sw-articles'); pg.select_option('#a-group',''); pg.click('[data-atab=attente]'); check('nom à jour sur les articles déjà reçus',['société','arts'] in [x.split() for x in pg.locator('.asrc').all_inner_texts()]); pg.click('#sw-admin')
        pg.click('[data-tab=reglages]'); check('compte : signer et relais','Le signer répond' in pg.inner_text('#compte') and 'relay.exemple.fr' in pg.inner_text('#compte') and 'npub1' in pg.inner_text('#compte')); capture(pg,'p6',full_page=True)
        check('avancé replié puis ouvert',not pg.is_visible('#relays')); pg.click('text=Avancé'); check('avancé ouvert',pg.is_visible('#relays') and pg.is_visible('#conn-repo'))
        check('valeurs par défaut',pg.input_value('#s-inter')=='10' and pg.input_value('#s-expi')=='7')
        pg.fill('#s-client','Ma sélection'); pg.select_option('#s-inter','30'); check('modifications comptées','modification' in pg.inner_text('#savebar-text')); pg.click('#btn-save'); pg.wait_for_function("document.querySelector('#savebar').classList.contains('hidden')")
        check('réglages enregistrés','intervalle: 30\nexpiration: 7\nclient: Ma sélection' in G['main']['settings.txt'])
        pg.click('#btn-run-connexion'); pg.wait_for_timeout(300); check('vérifier la liaison',any('dispatches' in l[1] and '"connexion"' in l[2] for l in log))
        pg.click('[data-tab=suivi]'); pg.click('[data-fold=activity] .sh'); pg.click('#activity .item >> nth=0'); check('activité du flux','concours' in pg.inner_text('#activity')); pg.click('[data-fold=nostr-activity] .sh'); check('activité du compte, relais en échec','nos.lol' in pg.inner_text('#nostr-activity') and '1/2' in pg.inner_text('#nostr-activity')); capture(pg,'p7',full_page=True)
        check('Suivi : une seule carte ouverte',pg.evaluate("[...document.querySelectorAll('#tab-suivi [data-fold]')].filter(c=>!c.classList.contains('folded')).length")==1); pg.click('[data-fold=activity] .sh')
        pg.click('text=Voir la règle'); pg.wait_for_timeout(300); check('voir la règle : renommée depuis','existe plus' in pg.inner_text('#notice') or pg.locator('.flash').count()==1)
        for e,t in (('silence','Le signer ne répond pas'),('refus','Refusé par le signer'),('adresse','Adresse invalide'),('injoignable','Relais injoignable')):
            pg.evaluate("e=>{bunker={etat:e,message:'<b>x</b>'};render()}",e); pg.click('[data-tab=reglages]'); ok=t in pg.inner_text('#compte') and '<b>x</b>' in pg.inner_text('#compte'); pg.click('#sw-articles'); pg.click('[data-atab=valide]'); check('alerte : '+t,ok and t in pg.inner_text('#articles')); pg.click('#sw-admin')
        pg.evaluate("secretNames=new Set();render()"); check('secret absent signalé','Adresse absente' in pg.inner_text('#compte') and 'BUNKER_URL' in pg.inner_text('#compte')); capture(pg,'p8')
        pg.evaluate("accountRelays={etat:'absente',relais:[]};render()"); check('sans liste de relais','Aucune liste de relais' in pg.inner_text('#compte'))
        pg.click('#sw-articles'); pg.click('[data-atab=attente]'); pg.click('#btn-run-complet'); pg.wait_for_timeout(300); check('chercher des articles',any('dispatches' in l[1] and '"complet"' in l[2] for l in log)); pg.click('#sw-admin'); pg.click('[data-tab=flux]'); pg.click('#btn-run-analyse'); pg.wait_for_timeout(300); check('tester les flux',any('dispatches' in l[1] and '"analyse"' in l[2] for l in log))
        w=pg.evaluate('document.documentElement.scrollWidth'); check('aucun débordement en largeur',w<=390)
        # En-tête identique sur les deux pages ; « Chercher » seulement dans À valider
        haut=lambda:pg.evaluate("Math.round([...document.querySelectorAll('.tabs')].find(e=>e.offsetParent).getBoundingClientRect().top+scrollY)")
        place=lambda:pg.evaluate("['.topline > span','.hrow','#vswitch','#page-title'].map(q=>{const r=document.querySelector(q).getBoundingClientRect();return [Math.round(r.top+scrollY),Math.round(r.bottom+scrollY)]})")
        pg.click('#sw-admin'); pa=place(); pg.click('#sw-articles'); pp=place()
        check('dernier lancement sous le nom du bot, identique sur les deux pages',pa==pp and 5<=pa[1][0]-pa[0][1]<=8 and pa[1][1]<pa[2][0]<pa[3][0],(pa,pp))
        pg.click('#sw-admin')
        bas="""s=>{const c=document.querySelector(s),b=getComputedStyle(c,'::before'),a=getComputedStyle(c,'::after');return [getComputedStyle(c).paddingBottom,b.left,b.bottom,a.left,a.bottom,a.height]}"""
        for onglet,carte in (('flux','#communs .fcard[data-group=""]'),('flux','#communs .fcard:nth-child(2)'),('suivi','[data-fold=activity]'),('suivi','[data-fold=nostr-activity]')):
            pg.click(f'[data-tab={onglet}]'); plie=pg.locator(carte+'.folded').count()
            if plie: pg.click(carte+' > .sh')
            v=pg.evaluate(bas,carte); check(f'carte ouverte {carte} : bordure jointive avec la ligne du bas',v==['18px','-8px','-1px','-8px','-1px','1px'],v)
            if plie: pg.click(carte+' > .sh')
        pg.click('#sw-admin'); pg.click('[data-tab=flux]')
        v=pg.evaluate("[...document.querySelectorAll('#accounts .card')].map(c=>[!!c.querySelector('.item'),getComputedStyle(c.querySelector('.ginfo')).borderBottomWidth])")
        w=pg.evaluate("(()=>{const g=document.querySelector('#accounts .ginfo'),b=g.nextElementSibling;b.before(document.createElement('i'));const r=getComputedStyle(g).borderBottomWidth;b.previousSibling.remove();return r})()")
        check('ligne au-dessus du premier flux de chaque dossier, aucune sans flux',any(x for x,_ in v) and all(l==('1px' if x else '0px') for x,l in v) and w=='0px',(v,w))
        for largeur in (320,390):
            pg.set_viewport_size({'width':largeur,'height':844}); pg.click('#sw-admin'); pg.click('[data-tab=flux]'); a=haut(); s=pg.is_visible('#freq-label'); pg.click('#sw-articles'); v=[]
            for o in ('attente','valide','ecarte'): pg.click(f'[data-atab={o}]'); v.append(pg.is_visible('#btn-run-complet'))
            check(f'largeur {largeur} : même en-tête, bouton Chercher dans À valider seulement',haut()==a and s and pg.is_visible('#freq-label') and v==[True,False,False])
            for q in ('#sw-articles','#sw-admin','[data-tab=reglages]','[data-tab=suivi]','[data-tab=flux]'): pg.click(q); check(f'largeur {largeur} : rien ne déborde ({q})',pg.evaluate('document.documentElement.scrollWidth<=innerWidth'))
        pg.click('#btn-reorder'); r=[pg.evaluate("document.querySelector('#communs').hasAttribute('inert')"),pg.is_visible('#communs .fcard'),pg.is_disabled('#btn-new-group')]; pg.click('#btn-reorder')
        check('réorganiser : le reste est visible mais inactif, puis réactivé',r==[True]*3 and pg.is_enabled('#btn-new-group') and not pg.evaluate("document.querySelector('#communs').hasAttribute('inert')"))
        # Résumé : lien copié, texte collé à la place du titre, texte d'origine rétabli
        cx.grant_permissions(['clipboard-read','clipboard-write'],origin='https://page.test'); pg.click('#sw-articles'); pg.click('[data-atab=attente]')
        pg.evaluate("cfg.gpt='https://chatgpt.com/g/g-p-ab1-notes/project';renderArticles();document.addEventListener('click',e=>{if(e.target.closest('a.abtn'))e.preventDefault()},true)")
        c=pg.locator('.art').nth(0); ident=c.get_attribute('data-id'); a=pg.evaluate("i=>{const a=queue.find(x=>x.id===i);return [a.lien,a.note]}",ident); c=pg.locator(f'[data-id={ident}]')
        check('résumé : « Coller le résumé » absent au départ',c.locator('text=Coller le résumé').count()==0); c.locator('a.abtn').click(); pg.wait_for_timeout(900); check('résumé : lien copié',pg.evaluate('navigator.clipboard.readText()')==a[0])
        pg.evaluate("navigator.clipboard.writeText('**Mon résumé.**\\n\\n• un 🤡')"); c.locator('text=Coller le résumé').click(); pg.wait_for_timeout(300)
        check('résumé : remplace le titre, lien et hashtags gardés',pg.input_value('#note-text')=='Mon résumé.\n\n• un 🤡\n\n'+a[1][a[1].index(a[0]):]); pg.click('#note-reset'); check('résumé : texte d\'origine rétabli',pg.input_value('#note-text')==a[1]); pg.evaluate("closeNote();cfg.gpt='';saveCfg()")
        fail['absent']=True; pg.goto('https://page.test/#articles'); pg.reload(); pg.wait_for_selector('text=Rien à valider'); check('avant le premier lancement : liste vide, pas d\'erreur',True)
        live=EXEMPLE
        extra='flux-sept titre: b\nflux-sept seulement url: /u/\nflux-sept categorie: c\nflux-sept seulement titre: t\nflux-sept seulement categorie: k\nflux-sept inclusion: oui\nflux-sept ignorer url: /sport/\nflux-quatre seulement titre: zz\nabsent titre: q\nurl: /zz/\ntitre: commun\ncategorie: jeux\nligne pas comprise\n'
        r=pg.evaluate('''([f,g,t])=>{parseFeeds(f);parseGroups(g);parseFilters(t);const a=serializeFilters();parseFilters(a);const b=serializeFilters();return [a,b]}''',[live['feeds.txt'],live['dossiers.txt'],live['filtres.txt']+extra])
        check('rangement stable',r[0]==r[1] and '# ligne pas comprise' in r[1])
        b=r[0][r[0].index('# --- flux-sept ---'):]; b=b[:b.index('# --- flux-huit')]; check('rangement : catégorie, titre, url dans chaque bloc',b=='# --- flux-sept ---\nflux-sept inclusion: oui\n# Retenir seulement\nflux-sept seulement categorie: k\nflux-sept seulement titre: t\nflux-sept seulement url: /u/\n\n# Exclure\nflux-sept categorie: c\nflux-sept titre: b\nflux-sept url: /test-test/\n\n# Règles communes désactivées\nflux-sept ignorer url: /sport/\n\n')
        r=pg.evaluate('''([f,g,t])=>{parseFeeds(f);savedText=serializeFeeds();parseGroups(g);groupsSaved=serializeGroups();parseFilters(t);filtersRaw=t;filtersSaved=serializeFilters();const a=filtersDirty();moveGroup(0,1);const b=filtersDirty(),n=changeCount();return [a,b,n,serializeFilters()!==filtersSaved||groups.length<2]}''',[live['feeds.txt'],live['dossiers.txt'],live['filtres.txt']]); check('ranger ne compte pas comme une modification de filtre',r[0]==False and r[1]==False)
        check('inclusions et exclusions sous le nom',pg.evaluate('''()=>{feeds=[];parseFeeds('https://a.fr/rss un\\nhttps://b.fr/rss deux\\nhttps://c.fr/rss trois\\n');parseFilters('\\nun titre: a\\nun titre: b\\nun seulement titre: c\\nun inclusion: oui\\ndeux seulement titre: x\\ndeux seulement titre: y\\n');return ['un','deux','trois'].map(n=>feedRow(feeds.find(f=>f.account===n),[],false)[0].querySelector('.muted').textContent).join('|')}''')=='1 inclusion · 2 exclusions|2 inclusions en pause · 0 exclusion|0 inclusion · 0 exclusion')
        r=pg.evaluate('''()=>{const F='https://a.fr/rss un dossier=Politique-Économie\\nhttps://b.fr/rss deux dossier=IA\\n',D='Politique-Économie #x\\nIA\\n';parseFeeds(F);parseGroups(D);const a=serializeFeeds(),b=serializeGroups(),o=[a.includes('dossier=Politique-Économie'),b.includes('Politique-Économie #x')];parseFeeds(F.replace('=IA','=ia'));parseGroups(D);return [...o,groups.length===2,feeds[1].group==='IA']}'''); check('dossiers : majuscules et accents gardés, sans doublon',all(r),r)
        check('plus de « groupe » à l\'écran',pg.evaluate('''()=>{const h=document.body.cloneNode(true);h.querySelectorAll('script,style').forEach(x=>x.remove());return !/groupe/i.test(h.textContent+[...h.querySelectorAll('[aria-label],[placeholder],[title]')].map(x=>x.getAttribute('aria-label')+x.getAttribute('placeholder')+x.title).join())}'''))
        r=pg.evaluate("""()=>{feeds=[];parseFeeds('https://a.fr/rss un\\n');savedText=serializeFeeds();const go=(l)=>{activity={'https://a.fr/rss':{jours:{},lancement:l}};const x=feedRow(feeds[0],[],false)[0].querySelector('.fname');return x.textContent+'/'+(x.querySelector('.badge')||{className:''}).className+'/'+activityStatus('un',actOf('un'))};const e=[{url:'https://a.fr/rss',raison:'x'}];return [go({t:1,flux_erreur:[]}),go({t:1,flux_erreur:e}),go({t:1,flux_erreur:e,echecs:4}),go({t:1,flux_erreur:e,echecs:5})]}"""); check('flux non lu : orange, puis rouge au 5e échec',r==['un//g','unnon lu 1×/badge warn/o','unnon lu 4×/badge warn/o','unen erreur 5×/badge bad/r'])
        r=pg.evaluate("""()=>{feeds=[];parseFeeds('https://a.fr/rss un\\n');savedText=serializeFeeds();parseFilters('\\nurl: /c/\\nun titre: a\\n');filtersSaved=serializeFilters();activity=null;openFilterCards.clear();openOwn.clear();showView('main');render();showRule('un',{motif:'filtre',regle:'un titre: a'});const o=[document.querySelector('.propres').open,!!document.querySelector('.propres .flash')];filters=filters.concat([{compte:'parti',type:'exclure',champ:'titre',texte:'z'}]);openFilterCards.add('parti');render();return [...o,document.querySelector('[data-group=parti] .propres').open]}"""); check('voir la règle : filtres propres ouverts et règle montrée ; flux absent ouvert',r==[True,True,True])
        r=pg.evaluate("""()=>{const o=[],v=()=>{const b=[...document.querySelectorAll('#perm-val b')].pop();o.push(b.textContent+b.className)};cfg.actions=null;renderToken();v();setActions(true);v();cfg={};loadCfg();renderToken();v();setActions(false);v();const t=cfg.token;forgetToken();renderToken();v();cfg.token=t;saveCfg();return o}"""); check('permission Actions : couleurs, retenue, oubliée avec le jeton',r==['?p-warn','✓p-ok','✓p-ok','✗p-bad','?p-warn'])
        r=pg.evaluate("""()=>{feeds=[];const N=[];for(let i=0;i<14;i++)N.push('f'+i);parseGroups('d1\\nd2\\n');parseFeeds(N.map((n,i)=>'https://'+n+'.fr/rss '+n+' dossier=d'+(1+i%2)).join('\\n'));savedText=serializeFeeds();parseFilters('\\nurl: /c/\\nurl: /d/\\n'+N.map(n=>n+' titre: a').join('\\n')+'\\n');filtersSaved=serializeFilters();openFilterCards.clear();openOwn.clear();openCommons.clear();reorderMode=false;showView('main');showTab('flux');render();
      const q=s=>document.querySelector(s),y=s=>q(s).getBoundingClientRect().top,ouverts=()=>[...document.querySelectorAll('[data-feed].open')].map(x=>x.dataset.feed).join()+(q('#communs .fcard:not(.folded)')?'+communs':''),o=[],e=[];
      const touche=s=>{const b=q(s),m=q(s+' .st')?s+' .st':s;window.scrollTo(0,b.getBoundingClientRect().top+scrollY-400);const a=y(m);b.click();e.push(Math.abs(y(m)-a)<1.5)};
      touche('[data-feed=f2]');o.push(ouverts());touche('[data-feed=f9]');o.push(ouverts());
      const s1='.fbody details:not(.propres) summary',s2='.propres summary',d=()=>[...document.querySelectorAll('.fbody details')].map(x=>+x.open).join('');
      touche(s1);o.push(d());touche(s2);o.push(d());touche(s2);o.push(d());
      touche('#communs .sh');o.push(ouverts());touche('#communs .sh');o.push(ouverts());return [o.join('|'),e.every(Boolean),e.join()]}""")
        check('une seule carte ouverte par niveau, barre touchée immobile',r[0]=='f2|f9|10|01|00|+communs|' and r[1])
        r=pg.evaluate("""()=>{const o=[];const sv={...cfg};
      o.push(gptUrl('https://chatgpt.com/g/g-p-Ab1-notes/project?q=x')==='https://chatgpt.com/g/g-p-Ab1-notes/project',gptUrl('https://chatgpt.com/g/g-p-Ab1-notes/c/9')==='https://chatgpt.com/g/g-p-Ab1-notes',gptUrl('https://chatgpt.com/share/1')==='',gptUrl('https://faux.fr/https://chatgpt.com/g/g-a')==='',gptUrl('javascript:alert(1)')==='');
      cfg.gpt='https://chatgpt.com/g/g-p-Ab1-x';saveCfg();cfg={};loadCfg();o.push(cfg.gpt==='https://chatgpt.com/g/g-p-Ab1-x');forgetToken();loadCfg();o.push(cfg.gpt==='https://chatgpt.com/g/g-p-Ab1-x');
      const L='https://ex.fr/a?x=1&y=2',A={id:'zz1',lien:L,note:'📰 Titre\\n\\n'+L+'\\n#t',statut:'attente',date:1,titre:'Titre',nom:'n',flux:'u'};
      o.push(withSummary(A,'Intro')==='Intro\\n\\n'+L+'\\n#t',withSummary({...A,texte:'Ancienne\\n\\n'+L+'\\n#t'},'Intro')==='Intro\\n\\n'+L+'\\n#t');
      o.push(cleanSummary('**Gras** et [mot](https://a.fr) dit. ([a.fr](https://a.fr/?u=1))\\r\\n\\r\\n\\r\\nFin ')==='Gras et mot dit.\\n\\nFin');
      const b=gptButtons(A).querySelector('a');o.push(b.href==='https://chatgpt.com/g/g-p-Ab1-x');cfg.gpt='';o.push(gptButtons(A)===null);cfg={...sv};saveCfg();return o}"""); check('résumé par ChatGPT : adresse du projet, retenu, collage au bon endroit',all(r),r)
        pg.evaluate("scrollTo(0,120)"); pg.wait_for_timeout(500); y0=pg.evaluate("(()=>{notify('');scrollTo(0,120);return [scrollY,document.querySelector('#vswitch').getBoundingClientRect().top]})()"); pg.evaluate("notify('Souci','error')"); y1=pg.evaluate("[scrollY,document.querySelector('#vswitch').getBoundingClientRect().top]"); pg.wait_for_timeout(5400); reste=pg.locator('.bubble').count(); pg.click('.bubble'); parti=pg.locator('.bubble').count(); pg.evaluate("notify('Bien','ok')"); vu=pg.locator('.bubble').count(); pg.wait_for_timeout(5400)
        pg.evaluate("(()=>{scrollTo(0,0);notify('Souci','error')})()"); pg.wait_for_timeout(300); h=pg.evaluate("['.bubble','.topline > span'].map(q=>document.querySelector(q).getBoundingClientRect().top)"); pg.evaluate("notify('')")
        check('bulle : au niveau du nom du bot, sous la zone floue',h[0]>=44 and abs(h[0]-h[1])<=6,h)
        check('bulle : page immobile, erreur gardée puis fermée au toucher, message vert effacé seul',y0==y1 and [reste,parti,vu,pg.locator('.bubble').count()]==[1,0,1,0])
        check('aucune erreur JavaScript',not errs,errs)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as dossier:
        os.makedirs(dossier + "/faux")
        ecrire(dossier + "/faux/feedparser.py", FAUX_FEEDPARSER)
        ecrire(dossier + "/faux/websockets.py", FAUX_WEBSOCKETS)
        sys.path.insert(0, dossier + "/faux")
        os.environ.update(RECU=dossier + "/recu", BOT=str(BOT))
        if "page" not in ARGS:
            essais_bot(dossier)
        if "bot" not in ARGS:
            essais_page()
    print(f"\nTout est bon : {REUSSIS} essais réussis.")

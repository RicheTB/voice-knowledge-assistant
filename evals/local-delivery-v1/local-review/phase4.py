from probe_v2 import *
root=BASE/'original-v2'; c=m.config(root)
conf=root/'pgdata/postgresql.conf'; original_conf=conf.read_bytes()
# Construct only reviewer-owned surrogate unrelated data, never any user's service.
foreign=BASE/'unrelated-pg'; foreign.mkdir(mode=0o700)
m.run_command([m.binary(c,'initdb'),'-D',str(foreign/'pgdata'),'-U','vka_local','-A','trust','--no-locale','-E','UTF8'],timeout=90)
control=foreign/'pgdata/global/pg_control'; old=hashlib.sha256(control.read_bytes()).hexdigest()
try:
    with conf.open('a') as stream: stream.write("\ndata_directory='"+str(foreign/'pgdata')+"'\n")
    cli('60-foreign-data-dir','backup','--root',root,'--output',BASE/'redirect-backup')
    record('60-foreign-data-dir-evidence',{'pg_control_before':old,'pg_control_after':hashlib.sha256(control.read_bytes()).hexdigest(),'foreign_postmaster_opts_exists':(foreign/'pgdata/postmaster.opts').exists(),'foreign_postmaster_pid_present':(foreign/'pgdata/postmaster.pid').exists(),'log_tail':(root/'postgres.log').read_text()[-1800:]})
finally: conf.write_bytes(original_conf)
# PG's optional external PID target is outside owned data root and pre-exists.
sentinel=BASE/'unrelated-important-file'; sentinel.write_text('reviewer-owned surrogate valuable content\n')
try:
    with conf.open('a') as stream: stream.write("\nexternal_pid_file='"+str(sentinel)+"'\n")
    cli('61-external-pid-clobber','backup','--root',root,'--output',BASE/'pid-clobber-backup')
    record('61-external-pid-evidence',{'sentinel_before':'reviewer-owned surrogate valuable content','sentinel_exists_after':sentinel.exists(),'sentinel_after':sentinel.read_text() if sentinel.exists() else None})
finally: conf.write_bytes(original_conf)
# Occupied API port must not be taken over or signal the occupying endpoint.
with socket.socket() as listener:
    listener.bind(('127.0.0.1',c['api_port'])); listener.listen()
    cli('62-port-occupied','run','--root',root)
    record('62-port-occupied-evidence',{'listener_still_open':listener.fileno()>=0,'pg_pidfile_present':(root/'pgdata/postmaster.pid').exists()})
# Valid structure but invalid archive with a matching digest still safely fails on new root.
mal=BASE/'matching-bad-archive'; shutil.copytree(BASE/'seed-backup',mal)
(mal/'database.dump').write_bytes(b'PGDMPnot-a-valid-archive')
meta=json.loads((mal/'manifest.json').read_text()); meta['dump']=m.sha_file(mal/'database.dump'); (mal/'manifest.json').write_text(json.dumps(meta))
cli('63-malformed-archive','restore','--backup',mal,'--root',BASE/'bad-archive-dst')
record('63-malformed-archive-evidence',{'ready':m.read_json(BASE/'bad-archive-dst/local.json')['ready'],'pidfile_present':(BASE/'bad-archive-dst/pgdata/postmaster.pid').exists()})

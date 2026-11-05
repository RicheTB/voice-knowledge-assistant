from probe_v2 import *
root=BASE/'original-v2'; c=m.config(root); conf=root/'pgdata/postgresql.conf'; original=conf.read_bytes()
sentinel=BASE/'unrelated-important-file'
try:
    with conf.open('a') as stream: stream.write("\nexternal_pid_file='"+str(sentinel)+"'\n")
    cli('65-external-pid-clean-retry','backup','--root',root,'--output',BASE/'pid-clobber-clean')
    record('65-external-pid-evidence',{'sentinel_exists_after':sentinel.exists(),'sentinel_after':sentinel.read_text() if sentinel.exists() else None,'pg_pidfile_present':(root/'pgdata/postmaster.pid').exists()})
finally: conf.write_bytes(original)

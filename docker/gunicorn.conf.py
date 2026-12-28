import os

bind = "0.0.0.0:8000"
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
threads = int(os.environ.get("WEB_THREADS", "4"))
timeout = 120  # Large uploads on slow connections.
worker_tmp_dir = "/dev/shm"
accesslog = "-"
# %(U)s is the path without its query string, so download tokens never reach the logs.
access_log_format = '%(h)s "%(m)s %(U)s" %(s)s %(b)s %(M)sms'

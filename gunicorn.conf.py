"""Read by gunicorn at start, in the native and the Docker setup. Options on its command line go first."""

#: A chat answer keeps its connection open while the AI writes. Threads let the other pages load meanwhile.
threads = 8

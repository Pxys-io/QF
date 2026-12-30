import runpy, os, sys
sys.argv[0] = os.path.join(os.path.dirname(__file__), 'e2e_offline.py')
runpy.run_path(os.path.join(os.path.dirname(__file__), 'e2e_offline.py'), run_name='__main__')

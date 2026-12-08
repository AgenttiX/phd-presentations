"""Create all figures."""

from scripts.gw_figures import main as gw_main
from scripts.model import main as model_main
from scripts.ssm_process import main as ssm_main

gw_main()
model_main()
ssm_main()

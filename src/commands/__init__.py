"""命令分发。"""


def dispatch(a):
    from . import annotate_cmd, build_cmd, evaluate_cmd, infer_cmd, iterate_cmd

    {"build": build_cmd.run,
     "infer": infer_cmd.run,
     "annotate": annotate_cmd.run,
     "iterate": iterate_cmd.run,
     "evaluate": evaluate_cmd.run,
     }[a.command](a)

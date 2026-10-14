"""Emit phased GPT-2 block schedules for the existing Attention fabric."""

from pathlib import Path

import yaml

from .attention_kernels import core, index_ops


def row_index(width, summary, parameter=None):
  ops = [
    ("PHI_CONST", ["$3", "#0"], ["$0", "$8", "$24"]),
    ("DIV", ["$0", width], ["$0", "$25"]),
    ("MUL", ["$0", width], ["$0"]),
    ("SUB", ["$8", "$0"], ["$0"] if parameter is None else ["$8"]),
  ]
  if parameter is None:
    ops += [("ICMP_EQ", ["$0", "#0"], ["SOUTH"])]
  ops += [("ADD", ["$25", summary], ["SOUTH"])]
  if parameter is not None:
    ops += [("ADD", ["$8", parameter], ["SOUTH"])]
  return ops + [("ADD", ["$24", "#1"], ["$3"])]


def column_index(width, parameter):
  return [
    ("PHI_CONST", ["$3", "#0"], ["$0", "$8", "$24"]),
    ("DIV", ["$0", width], ["$0"]),
    ("MUL", ["$0", width], ["$0"]),
    ("SUB", ["$8", "$0"], ["$0"]),
    ("ADD", ["$0", parameter], ["SOUTH"]),
    ("ADD", ["$24", "#1"], ["$3"]),
  ]


def ln_schedules():
  summation = [
    ("PHI_CONST", ["$3", "arg0"], ["$0", "$25"]),
    ("LOAD", ["$0"], ["EAST"]),
    ("ADD", ["$25", "#1"], ["$3"]),
  ]
  sum_reduce = [
    ("ADD", ["WEST", "#128"], ["$0"]),
    ("PHI_CONST", ["$1", "#0"], ["$16"]),
    ("PHI_CONST", ["$18", "#0"], ["$24", "$18"]),
    ("SEL", ["NORTH", "$24", "$16"], ["$16"]),
    ("ADD", ["$0", "$16"], ["$1", "$8"]),
    ("DATA_MOV", ["NORTH"], ["$0"]),
    ("STORE", ["$8", "$0"], []),
  ]
  mean = [
    ("PHI_CONST", ["$27", "arg0"], ["$0", "$27"]),
    ("LOAD", ["$0"], ["$8"]),
    ("MUL", ["$8", "#64"], ["$8"]),
    ("DIV", ["$8", "arg2"], ["$8"]),
    ("SUB", ["$8", "#8192"], ["$8"]),
    ("PHI_CONST", ["$28", "arg1"], ["$0", "$28"]),
    ("STORE", ["$8", "$0"], []),
    ("ADD", ["$27", "#1"], ["$27"]),
    ("ADD", ["$28", "#1"], ["$28"]),
  ]
  squares = [
    ("PHI_CONST", ["$3", "arg0"], ["$0", "$25"]),
    ("LOAD", ["$0"], ["$8"]),
    ("MUL", ["$8", "#64"], ["$8"]),
    ("DATA_MOV", ["NORTH"], ["$0"]),
    ("LOAD", ["$0"], ["$16"]),
    ("SUB", ["$8", "$16"], ["$0", "$8"]),
    ("MUL", ["$0", "$8"], ["$0"]),
    ("DIV", ["$0", "#16"], ["EAST"]),
    ("ADD", ["$25", "#1"], ["$3"]),
  ]
  square_reduce = [
    ("DATA_MOV", ["WEST"], ["$0"]),
    ("PHI_CONST", ["$1", "#0"], ["$16"]),
    ("PHI_CONST", ["$18", "#0"], ["$24", "$18"]),
    ("SEL", ["NORTH", "$24", "$16"], ["$16"]),
    ("ADD", ["$0", "$16"], ["$1", "$8"]),
    ("DATA_MOV", ["NORTH"], ["$0"]),
    ("STORE", ["$8", "$0"], []),
  ]
  variance = [
    ("PHI_CONST", ["$27", "arg0"], ["$0", "$27"]),
    ("LOAD", ["$0"], ["$8"]),
    ("DIV", ["$8", "arg2"], ["$8"]),
    ("PHI_CONST", ["$28", "arg1"], ["$0", "$28"]),
    ("STORE", ["$8", "$0"], []),
    ("ADD", ["$27", "#1"], ["$27"]),
    ("ADD", ["$28", "#1"], ["$28"]),
  ]
  sqrt = [
    ("PHI_CONST", ["$27", "arg0"], ["$0", "$27"]),
    ("LOAD", ["$0"], ["$8"]),
    ("MUL", ["$8", "#16"], ["$8"]),
    ("ADD", ["$8", "#4096"], ["$8"]),
    ("PHI_CONST", ["$7", "#8192"], ["$16", "$7"]),
  ]
  for _ in range(10):
    sqrt += [
      ("DATA_MOV", ["$8"], ["$0", "$8"]),
      ("DATA_MOV", ["$16"], ["$16", "$24"]),
      ("DIV", ["$0", "$16"], ["$0"]),
      ("ADD", ["$0", "$24"], ["$0"]),
      ("DIV", ["$0", "#2"], ["$16"]),
    ]
  sqrt += [
    ("DATA_MOV", ["$16"], ["$16", "$24"]),
    ("DIV", ["$8", "$16"], ["$0", "$8"]),
    ("DATA_MOV", ["$24"], ["$16", "$24"]),
    ("ICMP_SLT", ["$0", "$24"], ["$0"]),
    ("SEL", ["$0", "$8", "$16"], ["$8"]),
    ("PHI_CONST", ["$28", "arg1"], ["$0", "$28"]),
    ("STORE", ["$8", "$0"], []),
    ("ADD", ["$27", "#1"], ["$27"]),
    ("ADD", ["$28", "#1"], ["$28"]),
  ]
  norm = [
    ("PHI_CONST", ["$3", "#0"], ["$0", "$25"]),
    ("ADD", ["$0", "arg0"], ["$0"]),
    ("LOAD", ["$0"], ["$8"]),
    ("MUL", ["$8", "#64"], ["$8"]),
    ("DATA_MOV", ["NORTH"], ["$0"]),
    ("LOAD", ["$0"], ["$16"]),
    ("SUB", ["$8", "$16"], ["$8"]),
    ("DATA_MOV", ["NORTH"], ["$0"]),
    ("LOAD", ["$0"], ["$16"]),
    ("MUL", ["$8", "$16"], ["EAST"]),
    ("ADD", ["$25", "#1"], ["$3"]),
  ]
  divide = [
    ("DATA_MOV", ["WEST"], ["$0", "$8", "$16"]),
    ("ICMP_SLT", ["$0", "#0"], ["$0", "$26"]),
    ("MUL", ["$16", "#-1"], ["$16"]),
    ("SEL", ["$0", "$16", "$8"], ["$8"]),
    ("DATA_MOV", ["NORTH"], ["$0"]),
    ("LOAD", ["$0"], ["$16"]),
    ("DIV", ["$8", "$16"], ["$8", "$16"]),
    ("MUL", ["$16", "#-1"], ["$16"]),
    ("SEL", ["$26", "$16", "$8"], ["EAST"]),
  ]
  affine = [
    ("PHI_CONST", ["$3", "#0"], ["$25"]),
    ("DATA_MOV", ["NORTH"], ["$0"]),
    ("LOAD", ["$0"], ["$16"]),
    ("ADD", ["WEST", "$16"], ["$8"]),
    ("DATA_MOV", ["$25"], ["$0", "$25"]),
    ("ADD", ["$0", "arg3"], ["$0"]),
    ("STORE", ["$8", "$0"], []),
    ("ADD", ["$25", "#1"], ["$3"]),
  ]
  # Index streams reset each row's reduction and reuse affine parameters by column.
  return dict(ln_sum={0: summation, 1: sum_reduce, 5: row_index("arg2", "arg1")},
              ln_mean={0: mean},
              ln_squares={0: squares, 1: square_reduce,
                          4: index_ops("arg3", "arg1"),
                          5: row_index("arg3", "arg2")},
              ln_variance={0: variance}, ln_sqrt={0: sqrt},
              ln_norm={0: norm, 1: divide, 2: affine,
                       4: row_index("arg6", "arg4", "arg1"),
                       5: index_ops("arg6", "arg5"),
                       6: column_index("arg6", "arg2")})


def gelu_schedule():
  return [
    ("PHI_CONST", ["$3", "arg0"], ["$0", "$24"]),
    ("LOAD", ["$0"], ["$8"]),
    ("MUL", ["$8", "#4"], ["$0", "$8", "$16"]),
    ("ICMP_SLT", ["$0", "#0"], ["$0", "$25"]),
    ("MUL", ["$8", "#-1"], ["$8"]),
    ("SEL", ["$0", "$8", "$16"], ["$0", "$9", "$17"]),
    ("ICMP_SLT", ["$0", "#160"], ["$0"]),
    ("PHI_CONST", ["$26", "#160"], ["$16", "$26"]),
    ("SEL", ["$0", "$9", "$16"], ["$0"]),
    ("SUB", ["$0", "#160"], ["$0", "$8"]),
    ("MUL", ["$0", "$8"], ["$0"]),
    ("MUL", ["$0", "#591"], ["$0"]),
    ("PHI_CONST", ["$27", "#12"], ["$16", "$27"]),
    ("SHR", ["$0", "$16"], ["$8", "$16"]),
    ("PHI_CONST", ["$28", "#8192"], ["$0", "$28"]),
    ("SUB", ["$0", "$8"], ["$8"]),
    ("DATA_MOV", ["$25"], ["$0", "$30"]),
    ("SEL", ["$0", "$16", "$8"], ["$0"]),
    ("DATA_MOV", ["$17"], ["$8"]),
    ("MUL", ["$0", "$8"], ["$0"]),
    ("ADD", ["$0", "#4096"], ["$0"]),
    ("PHI_CONST", ["$29", "#13"], ["$16", "$29"]),
    ("SHR", ["$0", "$16"], ["$0", "$16"]),
    ("MUL", ["$0", "#-1"], ["$8"]),
    ("DATA_MOV", ["$30"], ["$0"]),
    ("SEL", ["$0", "$8", "$16"], ["$8"]),
    ("PHI_CONST", ["$31", "arg1"], ["$0", "$31"]),
    ("STORE", ["$8", "$0"], []),
    ("ADD", ["$31", "#1"], ["$31"]),
    ("ADD", ["$24", "#1"], ["$3"]),
  ]


def clamp_ops():
  return [
    ("DATA_MOV", ["$8"], ["$0", "$8"]),
    ("ICMP_SLT", ["$0", "#-128"], ["$0"]),
    ("PHI_CONST", ["$27", "#-128"], ["$16", "$27"]),
    ("SEL", ["$0", "$16", "$8"], ["$0", "$8"]),
    ("ICMP_SLT", ["$0", "#128"], ["$0"]),
    ("PHI_CONST", ["$28", "#127"], ["$16", "$28"]),
    ("SEL", ["$0", "$8", "$16"], ["$8"]),
  ]


def requant_schedule():
  return [
    ("PHI_CONST", ["$3", "arg0"], ["$0", "$24"]),
    ("LOAD", ["$0"], ["$0", "$8", "$16"]),
    ("ICMP_SLT", ["$0", "#0"], ["$0", "$26"]),
    ("MUL", ["$16", "#-1"], ["$16"]),
    ("SEL", ["$0", "$16", "$8"], ["$8"]),
    ("PHI_CONST", ["$29", "arg2"], ["$0", "$29"]),
    ("DIV", ["$0", "#2"], ["$16"]),
    ("ADD", ["$8", "$16"], ["$8"]),
    ("DIV", ["$8", "arg2"], ["$8", "$16"]),
    ("MUL", ["$16", "#-1"], ["$16"]),
    ("SEL", ["$26", "$16", "$8"], ["$8"]),
  ] + clamp_ops() + [
    ("PHI_CONST", ["$31", "arg1"], ["$0", "$31"]),
    ("STORE", ["$8", "$0"], []),
    ("ADD", ["$31", "#1"], ["$31"]),
    ("ADD", ["$24", "#1"], ["$3"]),
  ]


def residual_schedule():
  return [
    ("PHI_CONST", ["$3", "arg0"], ["$0", "$25"]),
    ("LOAD", ["$0"], ["$8"]),
    ("PHI_CONST", ["$26", "arg1"], ["$0", "$26"]),
    ("LOAD", ["$0"], ["$16"]),
    ("ADD", ["$8", "$16"], ["$8"]),
  ] + clamp_ops() + [
    ("PHI_CONST", ["$24", "arg2"], ["$0", "$24"]),
    ("STORE", ["$8", "$0"], []),
    ("ADD", ["$24", "#1"], ["$24"]),
    ("ADD", ["$26", "#1"], ["$26"]),
    ("ADD", ["$25", "#1"], ["$3"]),
  ]


def activation_schedules():
  # Keep GELU's arithmetic, but stream its Q6 result instead of storing it.
  producer = gelu_schedule()
  producer[-5] = ("SEL", ["$0", "$8", "$16"], ["EAST"])
  del producer[-4:-1]
  # Consume that stream, round by four and saturate to the block's Q4 format.
  consumer = [("DATA_MOV", ["WEST"], ["$0", "$8", "$16"])]
  consumer += [
    (opcode, ["#4" if source == "arg2" else source for source in sources], destinations)
    for opcode, sources, destinations in requant_schedule()[2:-1]
  ]
  return {0: producer, 1: consumer}


def schedules():
  pipelines = ln_schedules() | dict(gelu={0: gelu_schedule()},
                                   requant={0: requant_schedule()},
                                   residual={0: residual_schedule()},
                                   activation=activation_schedules())
  return {name: (max(map(len, stages.values())),
                 [core(tile, ops) for tile, ops in stages.items()])
          for name, stages in pipelines.items()}


def main():
  for name, (ii, cores) in schedules().items():
    path = Path(__file__).with_name(f"block_{name}.yaml")
    design = dict(array_config=dict(columns=4, rows=4, compiled_ii=ii,
                                    cores=cores))
    path.write_text("# Generated by block_kernels.py.\n" + yaml.safe_dump(design, sort_keys=False))


if __name__ == "__main__":
  main()

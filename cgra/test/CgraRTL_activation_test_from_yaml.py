"""Fused Q4 GELU on the existing Attention fabric, including resident reuse."""

from . import CgraRTL_attention_test_from_yaml as runner
from .CgraRTL_block_test_from_yaml import execute, gelu, requant


def test_activation(cmdline_opts):
  dut = runner.make_dut(cmdline_opts["test_verilog"])
  cases = [list(range(-128, 128)), [127, -128, 0, -1, 1, -40, 40, -39, 39]]
  for run, values in enumerate(cases):
    source, output = (0, 1024) if run == 0 else (4096, 8192)
    inputs = {source + index: value for index, value in enumerate(values)}
    expected = {output + index: requant(gelu(value), 4)
                for index, value in enumerate(values)}
    execute(dut, "activation", [source, output], len(values), inputs, expected,
            repeat=run != 0)

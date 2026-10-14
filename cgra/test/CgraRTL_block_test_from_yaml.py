"""Phased integer block kernels on the full 4x4 Attention fabric."""

import contextlib
import io
import math
from pathlib import Path

from pymtl3 import b1, b2

from . import CgraRTL_add_relu_test_from_yaml as common
from . import CgraRTL_attention_test_from_yaml as runner
from .CgraRTL_resident_test_from_yaml import static_commands
from ...lib.cmd_type import *
from ...validation.script_generator import ScriptFactory
from ...validation.test.block_kernels import schedules


def packets(name, bindings, elements):
  path = Path(__file__).resolve().parents[2] / "validation" / "test" / f"block_{name}.yaml"
  ii, _ = schedules()[name]
  factory = ScriptFactory(
    path=str(path), CtrlType=common.CtrlType, IntraCgraPktType=runner.Packet,
    CgraPayloadType=runner.Payload, TileInType=common.TileInType,
    FuOutType=common.FuOutType, CMD_CONFIG_input=CMD_CONFIG,
    FuInType=common.FuInType, ii=ii, loop_times=ii * elements,
    CMD_CONST_input=CMD_CONST,
    CMD_CONFIG_COUNT_PER_ITER_input=CMD_CONFIG_COUNT_PER_ITER,
    CMD_CONFIG_TOTAL_CTRL_COUNT_input=CMD_CONFIG_TOTAL_CTRL_COUNT,
    CMD_CONFIG_PROLOGUE_FU_input=CMD_CONFIG_PROLOGUE_FU,
    CMD_CONFIG_PROLOGUE_ROUTING_CROSSBAR_input=CMD_CONFIG_PROLOGUE_ROUTING_CROSSBAR,
    CMD_CONFIG_PROLOGUE_FU_CROSSBAR_input=CMD_CONFIG_PROLOGUE_FU_CROSSBAR,
    CMD_LAUNCH_input=CMD_LAUNCH, DataType=common.DataType,
    B1Type=b1, B2Type=b2, RegIdxType=common.RegIdxType,
    CtrlAddrType=runner.CtrlAddr, DataAddrType=runner.DataAddr,
    num_registers_per_reg_bank=8, bindings=bindings,
  )
  with contextlib.redirect_stdout(io.StringIO()):
    tiles = factory.makeVectorCGRAPkts()
  return [packet for tile in tiles.values() for packet in tile]


def execute(dut, name, args, count, inputs, expected, repeat=False):
  commands = [runner.Packet(dst=tile, payload=runner.Payload(CMD_REARM))
              for tile in range(16)]
  commands += [runner.memory_packet(CMD_STORE_REQUEST, address, value)
               for address, value in inputs.items()]
  config = packets(name, {f"arg{index}": value for index, value in enumerate(args)}, count)
  commands += [packet for packet in config
               if not repeat or int(packet.payload.cmd) not in static_commands]
  expected = {address: value & 0xffffffff for address, value in expected.items()}
  print(f"Block phase={name} elements={count}", flush=True)
  ii, cores = schedules()[name]
  targets = {int(tile["core_id"]) for tile in cores}
  runner.run_job(dut, commands, targets, expected, 20000 + count * ii * 6)


def norm_reference(values, gamma, beta):
  mean = sum(values) * 64 // len(values)
  squares = sum((value * 64 - mean) ** 2 // 16 for value in values)
  variance = squares // len(values)
  std = math.isqrt(variance * 16 + 4096)
  output = []
  for value, gain, offset in zip(values, gamma, beta):
    product = (value * 64 - mean) * gain
    quotient = abs(product) // std
    output.append((-quotient if product < 0 else quotient) + offset)
  return [sum(value + 128 for value in values), mean, squares, variance, std], output


def requant(value, divisor):
  magnitude = (abs(value) + divisor // 2) // divisor
  signed = -magnitude if value < 0 else magnitude
  return min(127, max(-128, signed))


def gelu(value):
  q = value * 4
  delta = min(abs(q), 160) - 160
  correction = (591 * delta * delta) >> 12
  gate = correction if q < 0 else 8192 - correction
  result = (abs(q) * gate + 4096) >> 13
  return -result if q < 0 else result


def layernorm(dut):
  for width, rows in ((8, 4), (128, 16), (768, 3)):
    cases = [
      [((index * 73 + 19) % 256) - 128 for index in range(width)],
      [-17] * width,
      [-128 if index % 2 == 0 else 127 for index in range(width)],
      [-1 if index % 2 == 0 else 0 for index in range(width)],
    ]
    gamma = [[-96, 0, 32, 64, 96][index % 5] for index in range(width)]
    beta = [(index % 7 - 3) * 8 for index in range(width)]
    batches = []
    for run, size in enumerate((rows, min(3, rows - 1))):
      # Separate slots retain intermediates while the next batch reuses a kernel.
      base = run * 16384
      count = size * width
      x, gain, bias, out = base, base + count, base + count + width, base + count + 2 * width
      total, mean, squares, variance, std = [out + count + size * index for index in range(5)]
      values = [cases[(row + 2 * run) % len(cases)] for row in range(size)]
      reference = [norm_reference(row, gamma, beta) for row in values]
      stats = [entry[0] for entry in reference]
      output = [value for entry in reference for value in entry[1]]
      inputs = {x + row * width + index: value
                for row, row_values in enumerate(values) for index, value in enumerate(row_values)}
      inputs.update({gain + index: value for index, value in enumerate(gamma)})
      inputs.update({bias + index: value for index, value in enumerate(beta)})
      phases = [
        ("ln_sum", [x, total, width], count, {total + row: value[0] for row, value in enumerate(stats)}),
        ("ln_mean", [total, mean, width], size, {mean + row: value[1] for row, value in enumerate(stats)}),
        ("ln_squares", [x, mean, squares, width], count, {squares + row: value[2] for row, value in enumerate(stats)}),
        ("ln_variance", [squares, variance, width], size, {variance + row: value[3] for row, value in enumerate(stats)}),
        ("ln_sqrt", [variance, std], size, {std + row: value[4] for row, value in enumerate(stats)}),
        ("ln_norm", [x, gain, bias, out, mean, std, width], count,
         {out + index: value for index, value in enumerate(output)}),
        ("requant", [out, out, 4], count,
         {out + index: requant(value, 4) for index, value in enumerate(output)}),
      ]
      batches.append((phases, inputs))
    for index in range(7):
      for run, (phases, inputs) in enumerate(batches):
        name, args, count, expected = phases[index]
        print(f"LayerNorm width={width} run={run}", flush=True)
        execute(dut, name, args, count, inputs if index == 0 else {}, expected, repeat=run != 0)


def test_block(cmdline_opts):
  dut = runner.make_dut(cmdline_opts["test_verilog"])
  layernorm(dut)
  values = list(range(-128, 128))
  expected = [gelu(value) for value in values]
  execute(dut, "gelu", [0, 1024], len(values), dict(enumerate(values)),
          {1024 + index: value for index, value in enumerate(expected)})
  execute(dut, "requant", [1024, 1024, 4], len(values), {},
          {1024 + index: requant(value, 4) for index, value in enumerate(expected)})
  values = [-2147483647, -65536, -515, -514, -513, -512, -511, -6, -2, -1,
            0, 1, 2, 6, 505, 506, 507, 508, 509, 65536, 2147483647]
  execute(dut, "requant", [0, 1024, 4], len(values), dict(enumerate(values)),
          {1024 + index: requant(value, 4) for index, value in enumerate(values)})
  left = [-128, -128, -1, 0, 1, 127, 127]
  right = [-128, 127, -1, 0, 1, -128, 127]
  inputs = dict(enumerate(left)) | {1024 + index: value for index, value in enumerate(right)}
  execute(dut, "residual", [0, 1024, 2048], len(left), inputs,
          {2048 + index: min(127, max(-128, a + b)) for index, (a, b) in enumerate(zip(left, right))})

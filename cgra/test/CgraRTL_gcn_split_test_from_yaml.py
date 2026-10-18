"""Resident CSR aggregation followed by the existing in-place ReLU mapping."""

import contextlib
import io
from pathlib import Path

from pymtl3 import b1, b2

from . import CgraRTL_add_relu_test_from_yaml as common
from . import CgraRTL_attention_test_from_yaml as runner
from .CgraRTL_resident_test_from_yaml import address_commands, static_commands
from ...lib.cmd_type import *
from ...validation.script_generator import ScriptFactory


def make_job(name, ii, steps, base, bindings):
  path = Path(__file__).resolve().parents[2] / "validation" / "test" / f"{name}.yaml"
  factory = ScriptFactory(
    path=str(path), CtrlType=common.CtrlType, IntraCgraPktType=runner.Packet,
    CgraPayloadType=runner.Payload, TileInType=common.TileInType,
    FuOutType=common.FuOutType, CMD_CONFIG_input=CMD_CONFIG,
    FuInType=common.FuInType, ii=ii, loop_times=steps,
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
  static, runtime, launch = [], [], []
  for packets in tiles.values():
    tile = int(packets[0].dst)
    runtime.append(runner.Packet(dst=tile, payload=runner.Payload(
      CMD_CONFIG_CTRL_LOWER_BOUND, data=common.DataType(base, 1))))
    for packet in packets:
      command = int(packet.payload.cmd)
      if command in address_commands:
        packet.payload.ctrl_addr = runner.CtrlAddr(int(packet.payload.ctrl_addr) + base)
      if command in static_commands:
        static.append(packet)
      elif command == CMD_LAUNCH:
        launch.append(packet)
      else:
        runtime.append(packet)
  return static, runtime + launch


def rearm():
  return [runner.Packet(dst=tile, payload=runner.Payload(CMD_REARM))
          for tile in range(16)]


def test_gcn_split(cmdline_opts):
  dut = runner.make_dut(cmdline_opts["test_verilog"])
  # This is the runtime ReLU mapping with input=output=0 and elements=32.
  relu_static, relu_runtime = make_job("relu", 5, 170, 16, {})
  cases = [([3, 0, 2], [10923, 8192, 16384]),
           ([4], [32768]),
           ([2, 0, 4, 1, 3], [4096, 8192, 6144, 12288, 2048])]
  for run, (neighbors, weights) in enumerate(cases):
    features, indices, edge_weights = 2048 + run * 1024, 8192, 8448
    first, channels, stride = 0, 32, 64
    values = [[((node * 197 + channel * 53 + run * 31) % 1025) - 512
               for channel in range(stride)] for node in range(5)]
    inputs = {features + node * stride + channel: value
              for node, row in enumerate(values) for channel, value in enumerate(row)}
    inputs.update({indices + index: node for index, node in enumerate(neighbors)})
    inputs.update({edge_weights + index: weight for index, weight in enumerate(weights)})
    inputs.update({channel: 0x12345678 for channel in range(channels)})
    totals = [sum(values[node][channel] * weight for node, weight in zip(neighbors, weights))
              for channel in range(first, first + channels)]
    args = [features, indices, edge_weights, 0,
            len(neighbors), first, len(neighbors) * channels, stride]
    bindings = {f"arg{i}": value for i, value in enumerate(args) if i != 6}
    static, runtime = make_job("gcn_aggregate", 10, 10 * channels * len(neighbors), 0, bindings)
    commands = rearm()
    if run == 0:
      commands += static + relu_static
    commands += [runner.memory_packet(CMD_STORE_REQUEST, address, value)
                 for address, value in inputs.items()]
    commands += runtime
    raw = {channel: total & 0xffffffff for channel, total in enumerate(totals)}
    print(f"GCN split aggregation run={run} degree={len(neighbors)} first={first}", flush=True)
    runner.run_job(dut, commands, {0, 1, 4, 5}, raw, 20000)
    expected = {channel: max(total, 0) for channel, total in enumerate(totals)}
    print(f"GCN split ReLU run={run}", flush=True)
    runner.run_job(dut, rearm() + relu_runtime, {2, 3, 6, 7, 9, 11}, expected, 5000)

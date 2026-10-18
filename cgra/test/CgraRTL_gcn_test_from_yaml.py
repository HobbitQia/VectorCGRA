"""CSR indexed, Q15 weighted GCN aggregation on the existing fabric."""

import contextlib
import io
from pathlib import Path

from pymtl3 import b1, b2

from . import CgraRTL_add_relu_test_from_yaml as common
from . import CgraRTL_attention_test_from_yaml as runner
from .CgraRTL_resident_test_from_yaml import static_commands
from ...lib.cmd_type import *
from ...validation.script_generator import ScriptFactory
from ...validation.test.gcn_kernels import schedule


def packets(bindings, elements):
  path = Path(__file__).resolve().parents[2] / "validation" / "test" / "gcn.yaml"
  ii, _ = schedule()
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


def test_gcn(cmdline_opts):
  dut = runner.make_dut(cmdline_opts["test_verilog"])
  cases = [([3, 0, 2], [10923, 8192, 16384], 0, 128, 128, 0),
           ([4], [32768], 7, 17, 128, 0),
           ([2, 0, 4, 1, 3], [4096, 8192, 6144, 12288, 2048], 61, 32, 128, 0),
           ([(index * 13) % 64 for index in range(64)], [512] * 64, 96, 32, 128, 0),
           ([4, 0, 2], [8192, 16384, 10923], 0, 64, 64, 64)]
  for run, (neighbors, weights, first, channels, stride, output_offset) in enumerate(cases):
    base = (run % 3) * 8192
    nodes = max(5, max(neighbors) + 1)
    features, indices = base, base + max(1024, nodes * stride)
    edge_weights, output = indices + 256, indices + 512 + output_offset
    values = [[((node * 197 + channel * 53 + run * 31) % 4097) - 2048
               for channel in range(stride)] for node in range(nodes)]
    inputs = {features + node * stride + channel: value
              for node, row in enumerate(values) for channel, value in enumerate(row)}
    inputs.update({indices + index: node for index, node in enumerate(neighbors)})
    inputs.update({edge_weights + index: weight for index, weight in enumerate(weights)})
    # Poison the destination: the register reduction must not depend on old SPM.
    inputs.update({output + channel: 0x12345678 for channel in range(first, first + channels)})
    expected = {}
    for channel in range(first, first + channels):
      total = sum(values[node][channel] * weight for node, weight in zip(neighbors, weights))
      expected[output + channel] = max(0, total)
    count = channels * len(neighbors)
    args = [features, indices, edge_weights, output, len(neighbors), first]
    bindings = dict(zip((f"arg{i}" for i in range(6)), args))
    bindings["arg7"] = stride
    commands = [runner.Packet(dst=tile, payload=runner.Payload(CMD_REARM))
                for tile in range(16)]
    commands += [runner.memory_packet(CMD_STORE_REQUEST, address, value)
                 for address, value in inputs.items()]
    commands += [packet for packet in packets(bindings, count)
                 if run == 0 or int(packet.payload.cmd) not in static_commands]
    print(f"GCN run={run} degree={len(neighbors)} first={first} channels={channels} stride={stride} output_offset={output_offset}", flush=True)
    ii, cores = schedule()
    targets = {int(tile["core_id"]) for tile in cores}
    runner.run_job(dut, commands, targets, expected, 20000 + count * ii * 6)

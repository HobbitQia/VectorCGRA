"""Resident, relocatable multirow causal integer Softmax reference."""

import contextlib
import io
from pathlib import Path

import pytest
from pymtl3 import DefaultPassGroup, b1, b2, mk_bits
from pymtl3.passes.backends.verilog import (
  VerilogPlaceholder, VerilogPlaceholderPass, VerilogTranslationImportPass,
  VerilogTranslationPass, VerilogVerilatorImportPass,
)

from . import CgraRTL_add_relu_test_from_yaml as common
from .CgraRTL_resident_test_from_yaml import address_commands, static_commands
from ..CgraWithContextSwitchRTL import CgraWithContextSwitchRTL
from ...fu.single.ExclusiveDivRTL import ExclusiveDivRTL
from ...lib.cmd_type import *
from ...lib.messages import mk_cgra_payload, mk_intra_cgra_pkt
from ...validation.script_generator import ScriptFactory

WORDS = 32768
CtrlAddr = mk_bits(6)
DataAddr = mk_bits(15)
Payload = mk_cgra_payload(common.DataType, DataAddr, common.CtrlType, CtrlAddr)
Packet = mk_intra_cgra_pkt(1, 1, 16, Payload)
PHASES = (("max", 16, 0), ("exp", 24, 16), ("norm", 16, 40))


def reference(values, origin):
  # Q/K scale 1/8 and d=64 turn raw score differences into Q8 with >>1.
  maxima, exps, sums, output = [], [], [], []
  for row, scores in enumerate(values):
    maximum = max(scores[:origin + row + 1])
    weights = []
    for column, score in enumerate(scores):
      delta = min((maximum - score) >> 1, 4096)
      exponent = (delta * 370) >> 16
      polynomial = 346 - delta + 177 * exponent
      weight = (polynomial * polynomial + 62885) >> (exponent + 2) if column <= origin + row else 0
      weights.append(weight)
    total = sum(weights)
    maxima.append(maximum)
    exps.extend(weights)
    sums.append(total)
    output.extend((weight * 127 + total // 2) // total for weight in weights)
  return maxima, exps, sums, output


def make_phase(name, ii, base, bindings, elements):
  path = Path(__file__).resolve().parents[2] / "validation" / "test" / f"attention_{name}.yaml"
  factory = ScriptFactory(
    path=str(path), CtrlType=common.CtrlType, IntraCgraPktType=Packet,
    CgraPayloadType=Payload, TileInType=common.TileInType,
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
    CtrlAddrType=CtrlAddr, DataAddrType=DataAddr,
    num_registers_per_reg_bank=8, bindings=bindings,
  )
  with contextlib.redirect_stdout(io.StringIO()):
    tiles = factory.makeVectorCGRAPkts()
  static, runtime, launch = [], [], []
  for packets in tiles.values():
    tile = int(packets[0].dst)
    runtime.append(Packet(dst=tile, payload=Payload(
      CMD_CONFIG_CTRL_LOWER_BOUND, data=common.DataType(base, 1))))
    for packet in packets:
      command = int(packet.payload.cmd)
      if command in address_commands:
        packet.payload.ctrl_addr = CtrlAddr(int(packet.payload.ctrl_addr) + base)
      if command in static_commands:
        static.append(packet)
      elif command == CMD_LAUNCH:
        launch.append(packet)
      else:
        runtime.append(packet)
  return static, runtime + launch, {int(packet.dst) for packet in launch}


def memory_packet(command, address, value=0):
  return Packet(payload=Payload(command, data=common.DataType(value & 0xffffffff, 1), data_addr=address))


def run_job(dut, packets, targets, expected, budget):
  queries = [memory_packet(CMD_LOAD_REQUEST, address) for address in expected]
  sent = queried = 0
  completed, received = set(), set()
  start = dut.sim_cycle_count()
  while dut.sim_cycle_count() - start < budget:
    packet = None
    if sent < len(packets):
      packet = packets[sent]
    elif completed == targets and queried < len(queries):
      packet = queries[queried]
    dut.recv_from_cpu_pkt.val @= packet is not None
    if packet is not None:
      dut.recv_from_cpu_pkt.msg @= packet
    dut.send_to_cpu_pkt.rdy @= dut.sim_cycle_count() % 5 != 0
    dut.sim_eval_combinational()
    if packet is not None and dut.recv_from_cpu_pkt.rdy:
      if sent < len(packets):
        sent += 1
      else:
        queried += 1
    if dut.send_to_cpu_pkt.val & dut.send_to_cpu_pkt.rdy:
      response = dut.send_to_cpu_pkt.msg
      if response.payload.cmd == CMD_COMPLETE:
        target = int(response.src)
        if target in completed or target not in targets:
          pytest.fail(f"Unexpected completion from tile {target}")
        completed.add(target)
      elif response.payload.cmd == CMD_LOAD_RESPONSE:
        address = int(response.payload.data_addr)
        value = int(response.payload.data.payload)
        if address in received or value != expected[address]:
          pytest.fail(f"Read {address}: got {value:#x}, expected {expected[address]:#x}")
        received.add(address)
      else:
        pytest.fail(f"Unexpected response {response}")
    dut.sim_tick()
    if sent == len(packets) and completed == targets and len(received) == len(expected):
      print(f"Job cycles={dut.sim_cycle_count() - start}, completions={sorted(completed)}, reads={len(received)}", flush=True)
      return
  pytest.fail(f"Attention timeout: sent={sent}/{len(packets)}, completions={completed}/{targets}, reads={len(received)}")


def make_dut(test_verilog):
  dut = CgraWithContextSwitchRTL(
    Payload, 1, 1, 4, 4, 64, WORDS, WORDS // 8, 8, 8, 64, 1, True,
    common.FunctionUnit, common.FuList + [ExclusiveDivRTL], "Mesh",
    {0: [0, WORDS - 1]}, common.idTo2d_map, is_multi_cgra=False,
  )
  dut.set_param("top.tile*.construct", ctrl_count_bits=16)
  dut.elaborate()
  for component in dut.get_all_components():
    if isinstance(component, VerilogPlaceholder):
      component.set_metadata(VerilogTranslationPass.explicit_module_name, "AttentionDiv")
  if test_verilog:
    dut.set_metadata(VerilogTranslationImportPass.enable, True)
    dut.set_metadata(VerilogTranslationPass.explicit_module_name, "AttentionCgra")
    # Optimize the host model for the full 128 KiB SPM reference run.
    dut.set_metadata(VerilogVerilatorImportPass.c_flags, "-O1")
    dut.set_metadata(VerilogVerilatorImportPass.vl_W_fatal, False)
    dut.set_metadata(VerilogVerilatorImportPass.vl_Wno_list,
                     ["UNSIGNED", "UNOPTFLAT", "WIDTH", "WIDTHCONCAT", "ALWCOMBORDER"])
  dut.apply(VerilogPlaceholderPass())
  dut = VerilogTranslationImportPass()(dut)
  dut.apply(DefaultPassGroup(linetrace=False))
  dut.cgra_id @= 0
  dut.address_lower @= 0
  dut.address_upper @= WORDS - 1
  dut.recv_from_cpu_pkt.val @= 0
  dut.recv_from_cpu_pkt.msg @= Packet()
  dut.send_to_cpu_pkt.rdy @= 1
  for direction in ("north", "south", "west", "east"):
    for port in getattr(dut, f"recv_data_on_boundary_{direction}"):
      port.val @= 0
      port.msg @= common.DataType()
    for port in getattr(dut, f"send_data_on_boundary_{direction}"):
      port.rdy @= 0
  dut.sim_reset()
  return dut


@pytest.mark.parametrize("columns,rows,origin", [(8, 3, 0), (7, 2, 4), (128, 16, 0), (128, 3, 125)])
def test_attention(cmdline_opts, columns, rows, origin):
  dut = make_dut(cmdline_opts["test_verilog"])
  for run in range(2):
    elements = columns * rows
    slot = run * 2048
    scores = [[((row * 139 + column * 397 + run * 53) % 4097) - 2048 - (row % 2) * 4096
               for column in range(columns)] for row in range(rows)]
    # Masked high values must not enter the maximum or denominator.
    for row in range(rows):
      for column in range(origin + row + 1, columns):
        scores[row][column] = 100000 + column
    maximum, exps, sums, output = reference(scores, origin)
    input_addr, max_addr = slot, 4096 + run * 16
    exp_addr, sum_addr, out_addr = 4160 + slot, 8256 + run * 16, 8320 + slot
    bindings = (
      dict(arg0=input_addr, arg1=max_addr, arg2=columns, arg3=origin),
      dict(arg0=input_addr, arg1=max_addr, arg2=exp_addr, arg3=sum_addr, arg4=columns, arg5=origin),
      dict(arg0=exp_addr, arg1=sum_addr, arg2=out_addr, arg3=columns),
    )
    jobs = [make_phase(*phase, args, elements) for phase, args in zip(PHASES, bindings)]
    expected = (
      {max_addr + row: value & 0xffffffff for row, value in enumerate(maximum)},
      {exp_addr + index: value for index, value in enumerate(exps)} | {sum_addr + row: value for row, value in enumerate(sums)},
      {out_addr + index: value for index, value in enumerate(output)},
    )
    for phase, (static, runtime, targets) in enumerate(jobs):
      packets = []
      if run == 0 and phase == 0:
        packets.extend(packet for job in jobs for packet in job[0])
      if run != 0 or phase != 0:
        packets.extend(Packet(dst=tile, payload=Payload(CMD_REARM)) for tile in range(16))
      if phase == 0:
        packets.extend(memory_packet(CMD_STORE_REQUEST, input_addr + row * columns + column, score)
                       for row, values in enumerate(scores) for column, score in enumerate(values))
      packets.extend(runtime)
      print(f"Attention N={columns} rows={rows} origin={origin} run={run} phase={PHASES[phase][0]}", flush=True)
      run_job(dut, packets, targets, expected[phase], 10000 + elements * 200)

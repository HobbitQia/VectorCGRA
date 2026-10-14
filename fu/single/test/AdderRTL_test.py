"""
==========================================================================
AluRTL_test.py
==========================================================================
Test cases for all functional units.

Author : Cheng Tan
  Date : November 27, 2019
"""

import pytest

from pymtl3 import *
from pymtl3.passes.backends.verilog import VerilogTranslationPass
from pymtl3.stdlib.test_utils import config_model_with_cmdline_opts
from ..AdderRTL import AdderRTL
from ....lib.basic.val_rdy.SourceRTL import SourceRTL as ValRdyTestSrcRTL
from ....lib.basic.val_rdy.SinkRTL import SinkRTL as ValRdyTestSinkRTL
from ....lib.messages import *
from ....lib.opt_type import *
from ....mem.const.ConstQueueRTL import ConstQueueRTL

#-------------------------------------------------------------------------
# Test harness
#-------------------------------------------------------------------------

class TestHarness(Component):

  def construct(s, FunctionUnit, IntraCgraPktType, DataType, ConfigType,
                num_inports, num_outports, data_mem_size,
                src0_msgs, src1_msgs, src_const,
                ctrl_msgs, sink_msgs):

    s.src_in0 = ValRdyTestSrcRTL(DataType, src0_msgs)
    s.src_in1 = ValRdyTestSrcRTL(DataType, src1_msgs)
    s.src_opt = ValRdyTestSrcRTL(ConfigType, ctrl_msgs)
    s.sink_out = ValRdyTestSinkRTL(DataType, sink_msgs)

    s.const_queue = ConstQueueRTL(DataType, src_const)
    s.dut = FunctionUnit(IntraCgraPktType, num_inports, num_outports)

    connect(s.src_in0.send, s.dut.recv_in[0])
    connect(s.src_in1.send, s.dut.recv_in[1])
    connect(s.dut.recv_const, s.const_queue.send_const)
    connect(s.src_opt.send, s.dut.recv_opt)
    connect(s.dut.send_out[0], s.sink_out.recv)

  def done(s):
    return s.src_in0.done() and \
           s.src_opt.done() and \
           s.sink_out.done()

  def line_trace(s):
    return s.dut.line_trace()

def run_sim(test_harness, max_cycles = 20):
  test_harness.elaborate()
  test_harness.apply(DefaultPassGroup())
  test_harness.sim_reset()

  # Run simulation
  ncycles = 0
  print()
  print("{}:{}".format(ncycles, test_harness.line_trace()))
  while not test_harness.done() and ncycles < max_cycles:
    test_harness.sim_tick()
    ncycles += 1
    print("{}:{}".format(ncycles, test_harness.line_trace()))

  # Check timeout
  assert ncycles < max_cycles

  test_harness.sim_tick()
  test_harness.sim_tick()
  test_harness.sim_tick()

def test_alu():
  FU = AdderRTL
  DataType = mk_data(16, 1)
  PredType = mk_predicate(1, 1)
  num_inports = 2
  num_outports = 1
  ConfigType = mk_ctrl(num_inports, num_outports)
  FuInType = mk_bits(clog2(num_inports + 1))
  
  data_mem_size = 8
  ctrl_mem_size = 8
  DataAddrType  = mk_bits(clog2(data_mem_size))
  CtrlAddrType  = mk_bits(clog2(ctrl_mem_size))
  CgraPayloadType = mk_cgra_payload(DataType, DataAddrType, ConfigType, CtrlAddrType)
  IntraCgraPktType = mk_intra_cgra_pkt(1, 1, 1, CgraPayloadType)

  pickRegister  = [FuInType(x + 1) for x in range(num_inports)]
  src_in0       = [DataType(1, 1), DataType(7, 1), DataType(4, 1)]
  src_in1       = [                DataType(3, 0),                 DataType(1, 1)]
  src_const     = [DataType(5, 1),                 DataType(2, 1), DataType(7, 1)]
  sink_out      = [DataType(6, 1), DataType(4, 0), DataType(6, 1)]
  src_opt       = [ConfigType(OPT_ADD_CONST, pickRegister),
                   ConfigType(OPT_SUB,       pickRegister),
                   ConfigType(OPT_ADD_CONST, pickRegister)]

  th = TestHarness(FU, IntraCgraPktType, DataType, ConfigType, num_inports,
                   num_outports, data_mem_size, src_in0, src_in1,
                   src_const, src_opt, sink_out)
  run_sim(th)


def test_sub_const_handshake(cmdline_opts):
  DataType = mk_data(32, 1)
  CtrlType = mk_ctrl(2, 1)
  Payload = mk_cgra_payload(DataType, mk_bits(7), CtrlType, mk_bits(6))
  Packet = mk_intra_cgra_pkt(1, 1, 1, Payload)
  dut = AdderRTL(Packet, 2, 1)
  dut.set_metadata(VerilogTranslationPass.explicit_module_name, "AdderConst")
  dut = config_model_with_cmdline_opts(dut, cmdline_opts, [])
  dut.apply(DefaultPassGroup())
  dut.sim_reset()
  dut.clear @= 0
  dut.ctrl_addr_inport @= 0
  dut.recv_from_ctrl_mem.val @= 0
  dut.recv_from_ctrl_mem.msg @= Payload()
  dut.send_to_ctrl_mem.rdy @= 0
  dut.to_mem_raddr.rdy @= 0
  dut.to_mem_waddr.rdy @= 0
  dut.to_mem_wdata.rdy @= 0
  dut.from_mem_rdata.val @= 0
  dut.from_mem_rdata.msg @= DataType()
  dut.recv_in[1].val @= 1
  dut.recv_in[1].msg @= DataType(99, 1)
  dut.recv_opt.val @= 1
  constants = [160, 591]
  constant_index = 0
  operations = [(OPT_SUB_CONST, 128, -32), (OPT_ADD_CONST, 7, 598)]
  for opcode, value, expected in operations:
    dut.recv_opt.msg @= CtrlType(opcode, [mk_bits(2)(1), mk_bits(2)(2)])
    dut.recv_in[0].msg @= DataType(value, 1)
    dut.recv_const.msg @= DataType(constants[constant_index], 1)
    # Hold the same instruction through backpressure and missing operands.
    for input_valid, const_valid, ready in [(1, 1, 0), (0, 1, 1), (1, 0, 1), (1, 1, 1)]:
      dut.recv_in[0].val @= input_valid
      dut.recv_const.val @= const_valid
      dut.send_out[0].rdy @= ready
      dut.sim_eval_combinational()
      valid = input_valid & const_valid
      fire = valid & ready
      observed = tuple(int(signal) for signal in (
        dut.send_out[0].val, dut.recv_in[0].rdy, dut.recv_const.rdy,
        dut.recv_opt.rdy, dut.recv_in[1].rdy))
      if observed != (valid, fire, fire, fire, 0):
        pytest.fail(f"Immediate operation handshake: {observed}, expected {(valid, fire, fire, fire, 0)}")
      if valid and dut.send_out[0].msg != DataType(expected & 0xffffffff, 1):
        pytest.fail(f"Immediate result: {dut.send_out[0].msg}, expected {expected}")
      constant_index += int(dut.recv_const.val & dut.recv_const.rdy)
      dut.sim_tick()
  if constant_index != len(constants):
    pytest.fail(f"Consumed {constant_index} constants, expected {len(constants)}")

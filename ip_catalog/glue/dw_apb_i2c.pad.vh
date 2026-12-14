  // ---- {{u}}: I2C 开漏 pad（IP 给 oe，pad 的三态在这里包）----
  assign {{pin.i2c_scl}} = {{net.ic_clk_oe}} ? 1'b0 : 1'bz;
  assign {{pin.i2c_sda}} = {{net.ic_data_oe}} ? 1'b0 : 1'bz;

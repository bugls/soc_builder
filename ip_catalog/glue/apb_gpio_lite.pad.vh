  // ---- {{u}}: GPIO pad 三态 ----
  genvar gi_{{u}};
  generate
    for (gi_{{u}} = 0; gi_{{u}} < {{param.WIDTH}}; gi_{{u}} = gi_{{u}} + 1) begin : pad_{{u}}
      assign {{pin.gpio}}[gi_{{u}}] = {{net.gpio_oe}}[gi_{{u}}] ? {{net.gpio_out}}[gi_{{u}}] : 1'bz;
      assign {{net.gpio_in}}[gi_{{u}}] = {{pin.gpio}}[gi_{{u}}];
    end
  endgenerate

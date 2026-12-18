# Further filament settings (`settings` / `nozzle_overrides`)

Orca filament settings without a fixed Spoolman field. They go into the JSON field "Weitere Profilwerte" through `spool_filament_update` `settings` (all nozzles), or into `nozzle_overrides["<diameter>"]` (one nozzle). Everything with a fixed field is documented in SKILL.md and must not be set here.

- Give one value per key as text or number: `{"filament_retraction_length": "0.8"}`. Bool: "1" or "0". Enum: one of the listed values. Percent: number with or without "%".
- `settings` and `nozzle_overrides` replace what is stored: read with `spool_filament` first, then send the complete object with your change.
- Use only keys listed here. Keys that are no Orca filament setting are dropped from the profile.
- Plate temperatures: `bed_temp` / `bed_temp_*` set the first layer to the same value. Only a different first-layer bed temperature (`*_plate_temp_initial_layer`), or the plates without own field (`eng_plate_temp`, `supertack_plate_temp`, `textured_cool_plate_temp`), go here.

## Temperatures
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `cool_plate_temp_initial_layer` | Int | °C | First layer bed temperature: This is the bed temperature of the first layer. |
| `eng_plate_temp` | Int | °C | Bed temperature: This is the bed temperature for layers except for the first one. |
| `eng_plate_temp_initial_layer` | Int | °C | First layer bed temperature: This is the bed temperature of the first layer. |
| `filament_flush_temp` | Int | °C | Flush temperature: Temperature when flushing filament. |
| `filament_flush_temp_fast` | Int | °C | Flush temperature: Flush temperature used in fast purge mode. |
| `hot_plate_temp_initial_layer` | Int | °C | First layer bed temperature: This is the bed temperature of the first layer. |
| `idle_temperature` | Int | °C | Idle temperature: Nozzle temperature when the tool is currently not used in multi-tool setups. |
| `supertack_plate_temp` | Int | °C | Bed temperature: This is the bed temperature for layers except for the first one. |
| `supertack_plate_temp_initial_layer` | Int | °C | First layer bed temperature: This is the bed temperature of the first layer. |
| `temperature_vitrification` | Int | °C | Softening temperature: The material softens at this temperature, so when the bed temperature is equal to or greater than this, it's highly recommended to open the front door and/or... |
| `textured_cool_plate_temp` | Int | °C | Bed temperature: This is the bed temperature for layers except for the first one. |
| `textured_cool_plate_temp_initial_layer` | Int | °C | First layer bed temperature: This is the bed temperature of the first layer. |
| `textured_plate_temp_initial_layer` | Int | °C | First layer bed temperature: This is the bed temperature of the first layer. |

## Chamber and air filtration
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `activate_air_filtration` | Bool |  | Air filtration: Turns on the chamber exhaust/filtration fan (M106 P3 S0-255). |
| `activate_chamber_temp_control` | Bool |  | Active chamber heating: Automatically heats the chamber before printing starts (M191 before start G-code) and turns the heater off when finished (M141). |
| `chamber_minimal_temperature` | Int | °C | Chamber minimal temperature: This is the chamber temperature at which printing should start, while the chamber continues heating toward the "Target" chamber temperature. |
| `chamber_temperature` | Int | °C | Chamber temperature: For high-temperature materials like ABS, ASA, PC, and PA, a higher chamber temperature can help suppress or reduce warping and potentially lead to higher int... |
| `complete_print_exhaust_fan_speed` | Int | % | Fan speed: Speed of exhaust fan after printing completes. |
| `during_print_exhaust_fan_speed` | Int | % | Fan speed: Speed of exhaust fan during printing. |

## Cooling and fans
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `additional_cooling_fan_speed` | Int | % | Aux fan speed: Speed for the auxiliary part cooling fan (M106 P2 S0-255) after the initial no-cooling layers. |
| `additional_fan_full_speed_layer` | Int |  | Full fan speed at layer: Auxiliary fan speed will be ramped up linearly from layer "For the first" to maximum at layer "Full fan speed at layer". |
| `close_additional_fan_first_x_layers` | Int | layers | For the first: Set special auxiliary cooling fan for the first certain layers. |
| `close_fan_the_first_x_layers` | Int | layers | No cooling for the first: Turn off all cooling fans for the first few layers. |
| `dont_slow_down_outer_wall` | Bool |  | Don't slow down outer walls: If enabled, this setting will ensure external perimeters are not slowed down to meet the minimum layer time. |
| `enable_overhang_bridge_fan` | Bool |  | Force cooling for overhangs and bridges: Enable this option to allow adjustment of the part cooling fan speed for specifically for overhangs, internal and external bridges. |
| `fan_cooling_layer_time` | Float | s | Layer time: The part cooling fan will be enabled for layers where the estimated time is shorter than this value. |
| `first_x_layer_fan_speed` | Float | % | Fan speed: Special auxiliary cooling fan speed, effective only for the first x layers. |
| `full_fan_speed_layer` | Int | layer | Full fan speed at layer: Fan speed will be ramped up linearly from zero at layer "close_fan_the_first_x_layers" to maximum at layer "full_fan_speed_layer". |
| `initial_layer_fan_speed` | Int | % | First layer fan speed: Sets an exact fan speed for the first layer, overriding all other cooling settings. |
| `internal_bridge_fan_speed` | Int | % | Internal bridges fan speed: The part cooling fan speed used for all internal bridges. |
| `ironing_fan_speed` | Int | % | Ironing fan speed: This part cooling fan speed is applied when ironing. |
| `overhang_fan_speed` | Int | % | Overhangs and external bridges fan speed: Use this part cooling fan speed when printing bridges or overhang walls with an overhang threshold that exceeds the value set in the 'Overhangs cooling thres... |
| `overhang_fan_threshold` | Enum (0%, 10%, 25%, 50%, 75%, 95%) |  | Overhang cooling activation threshold: When the overhang exceeds this specified threshold, force the cooling fan to run at the 'Overhang Fan Speed' set below. |
| `reduce_fan_stop_start_freq` | Bool |  | Keep fan always on: Enabling this setting means that part cooling fan will never stop entirely and will instead run at least at minimum speed to reduce the frequency of starting... |
| `slow_down_for_layer_cooling` | Bool |  | Slow printing down for better layer cooling: Enable this option to slow printing speed down to ensure that the final layer time is not shorter than the layer time threshold in "Max fan speed threshold",... |
| `slow_down_layer_time` | Float | s | Layer time: The printing speed in exported G-code will be slowed down when the estimated layer time is shorter than this value in order to get better cooling for these l... |
| `slow_down_min_speed` | Float | mm/s | Min print speed: The minimum print speed to which the printer slows down to maintain the minimum layer time defined above when the slowdown for better layer cooling is enabled. |
| `support_material_interface_fan_speed` | Int | % | Support interface fan speed: This part cooling fan speed is applied when printing support interfaces. |

## Flow and pressure advance
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `adaptive_pressure_advance` | Bool |  | Adaptive pressure advance (beta): The best Pressure Advance (PA) usually falls as speed and acceleration rise, so one fixed PA trades bulging slow corners against thin fast moves. |
| `adaptive_pressure_advance_bridges` | Float |  | Bridge pressure advance: Pressure Advance while bridging. |
| `adaptive_pressure_advance_model` | String |  | Adaptive PA measurements (beta): Calibrated PA, volumetric flow and acceleration triplets, one per line, separated by commas. |
| `adaptive_pressure_advance_overhangs` | Bool |  | Adaptive PA inside features (beta): Changes Pressure Advance within a feature when its flow changes, as on variable-width corners and overhangs. |
| `pellet_flow_coefficient` | Float |  | Pellet flow coefficient: Pellet flow coefficient is empirically derived and allows for volume calculation for pellet printers. |
| `volumetric_speed_coefficients` | String |  | Max volumetric speed multinomial coefficients |

## Retraction, wipe and Z-hop
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `filament_deretraction_speed` | Float | mm/s | Deretraction speed: Speed for reloading filament into the nozzle. |
| `filament_long_retractions_when_cut` | Bool |  | Long retraction when cut (beta): Experimental feature: Retracting and cutting off the filament at a longer distance during changes to minimize purge. |
| `filament_retract_after_wipe` | Percent | % | Retract amount after wipe: This is the length of fast retraction after wipe, relative to retraction length. |
| `filament_retract_before_wipe` | Percent | % | Retract amount before wipe: This is the length of fast retraction before a wipe, relative to retraction length. |
| `filament_retract_length_toolchange` | Float | mm | Retraction Length (Toolchange): When retraction is triggered before changing tool, filament is pulled back by the specified amount (the length is measured on raw filament, before it enters... |
| `filament_retract_lift_above` | Float | mm | Only lift Z above: If you set this to a positive value, Z lift will only take place above the specified absolute Z. |
| `filament_retract_lift_below` | Float | mm | Only lift Z below: If you set this to a positive value, Z lift will only take place below the specified absolute Z. |
| `filament_retract_lift_enforce` | Enum (All Surfaces, Top Only, Bottom Only, Top and Bottom) |  | On surfaces: Enforce Z-Hop behavior. |
| `filament_retract_restart_extra` | Float | mm | Extra length on restart: When the retraction is compensated after the travel move, the extruder will push this additional amount of filament. |
| `filament_retract_restart_extra_toolchange` | Float | mm | Extra length on restart (Toolchange): When the retraction is compensated after changing tool, the extruder will push this additional amount of filament. |
| `filament_retract_when_changing_layer` | Bool |  | Retract on layer change: This forces a retraction on layer changes. |
| `filament_retraction_distances_when_cut` | Float |  | Retraction distance when cut: Experimental feature: Retraction length before cutting off during filament change. |
| `filament_retraction_length` | Float | mm | Retraction Length: Some amount of material in extruder is pulled back to avoid ooze during long travel. |
| `filament_retraction_minimum_travel` | Float | mm | Travel distance threshold: Only trigger retraction when the travel distance is longer than this threshold. |
| `filament_retraction_speed` | Float | mm/s | Retraction speed: Speed for retracting filament from the nozzle. |
| `filament_wipe` | Bool |  | Wipe while retracting: This moves the nozzle along the last extrusion path when retracting to clean any leaked material on the nozzle. |
| `filament_wipe_distance` | Float | mm | Wipe distance: Describe how long the nozzle will move along the last path when retracting. |
| `filament_z_hop` | Float | mm | Z-hop height: Whenever there is a retraction, the nozzle is lifted a little to create clearance between the nozzle and the print. |
| `filament_z_hop_types` | Enum (Auto Lift, Normal Lift, Slope Lift, Spiral Lift) |  | Z-hop type: Type of Z-hop. |
| `long_retractions_when_ec` | Bool |  | Long retraction when extruder change |
| `retraction_distances_when_ec` | Float | mm | Retraction distance when extruder change |

## Ironing
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `filament_ironing_flow` | Percent | % | Ironing flow: Filament-specific override for ironing flow. |
| `filament_ironing_inset` | Float | mm | Ironing inset: Filament-specific override for ironing inset. |
| `filament_ironing_spacing` | Float | mm | Ironing line spacing: Filament-specific override for ironing line spacing. |
| `filament_ironing_speed` | Float | mm/s | Ironing speed: Filament-specific override for ironing speed. |

## Tool change, ramming and prime tower
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `filament_change_length` | Float | mm | Filament ramming length: When changing the extruder, it is recommended to extrude a certain length of filament from the original extruder. |
| `filament_change_length_nc` | Float | mm | Hotend change: When changing the hotend, it is recommended to extrude a certain length of filament from the original nozzle. |
| `filament_cooling_final_speed` | Float | mm/s | Speed of the last cooling move: Cooling moves are gradually accelerating towards this speed. |
| `filament_cooling_initial_speed` | Float | mm/s | Speed of the first cooling move: Cooling moves are gradually accelerating beginning at this speed. |
| `filament_cooling_moves` | Int |  | Number of cooling moves: Filament is cooled by being moved back and forth in the cooling tubes. |
| `filament_flush_volumetric_speed` | Float | mm³/s | Flush volumetric speed: Volumetric speed when flushing filament. |
| `filament_loading_speed` | Float | mm/s | Loading speed: Speed used for loading the filament on the wipe tower. |
| `filament_loading_speed_start` | Float | mm/s | Loading speed at the start: Speed used at the very beginning of loading phase. |
| `filament_minimal_purge_on_wipe_tower` | Float | mm³ | Minimal purge on wipe tower: After a tool change, the exact position of the newly loaded filament inside the nozzle may not be known, and the filament pressure is likely not yet stable. |
| `filament_multitool_ramming` | Bool |  | Enable ramming for multi-tool setups: Perform ramming when using a multi-tool printer. |
| `filament_multitool_ramming_flow` | Float | mm³/s | Multi-tool ramming flow: Flow used for ramming the filament before the tool change. |
| `filament_multitool_ramming_volume` | Float | mm³ | Multi-tool ramming volume: The volume to be rammed before the tool change. |
| `filament_pre_cooling_temperature` | Int | °C | Extruder change: To prevent oozing, the nozzle temperature will be cooled during ramming. |
| `filament_pre_cooling_temperature_nc` | Int | °C | Hotend change: To prevent oozing, the nozzle temperature will be cooled during ramming. |
| `filament_prime_volume` | Float | mm³ | Filament change: The volume of material required to prime the extruder on the tower, excluding a hotend change. |
| `filament_prime_volume_nc` | Float | mm³ | Hotend change: The volume of material required to prime the extruder for a hotend change on the tower. |
| `filament_ramming_parameters` | String |  | Ramming parameters: This string is edited by RammingDialog and contains ramming specific parameters. |
| `filament_ramming_travel_time` | Float | s | Extruder change: To prevent oozing, the nozzle will perform a reverse travel movement for a certain period after the ramming is complete. |
| `filament_ramming_travel_time_nc` | Float | s | Hotend change: To prevent oozing, the nozzle will perform a reverse travel movement for a certain period after the ramming is complete. |
| `filament_ramming_volumetric_speed` | Float | mm³/s | Extruder change: The maximum volumetric speed for ramming before extruder change, where -1 means using the maximum volumetric speed. |
| `filament_ramming_volumetric_speed_nc` | Float | mm³/s | Hotend change: The maximum volumetric speed for ramming before a hotend change, where -1 means using the maximum volumetric speed. |
| `filament_stamping_distance` | Float |  | Stamping distance measured from the center of the cooling tube: If set to non-zero value, filament is moved toward the nozzle between the individual cooling moves ("stamping"). |
| `filament_stamping_loading_speed` | Float |  | Stamping loading speed: Speed used for stamping. |
| `filament_toolchange_delay` | Float | s | Delay after unloading: Time to wait after the filament is unloaded. |
| `filament_tower_interface_pre_extrusion_dist` | Float | mm | Interface layer pre-extrusion distance: Pre-extrusion distance for prime tower interface layer (where different materials meet). |
| `filament_tower_interface_pre_extrusion_length` | Float | mm | Interface layer pre-extrusion length: Pre-extrusion length for prime tower interface layer (where different materials meet). |
| `filament_tower_interface_print_temp` | Int | °C | Interface layer print temperature: Print temperature for prime tower interface layer (where different materials meet). |
| `filament_tower_interface_purge_volume` | Float | mm | Interface layer purge length: Purge length for prime tower interface layer (where different materials meet). |
| `filament_tower_ironing_area` | Float | mm² | Tower ironing area: Ironing area for prime tower interface layer (where different materials meet). |
| `filament_unloading_speed` | Float | mm/s | Unloading speed: Speed used for unloading the filament on the wipe tower (does not affect initial part of unloading just after ramming). |
| `filament_unloading_speed_start` | Float | mm/s | Unloading speed at the start: Speed used for unloading the tip of the filament immediately after ramming. |

## Material properties
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `filament_is_support` | Bool |  | Support material: Support material is commonly used to print supports and support interfaces. |
| `filament_notes` | String |  | Filament notes: You can put your notes regarding the filament here. |
| `filament_soluble` | Bool |  | Soluble material: Soluble material is commonly used to print supports and support interfaces. |

## Custom G-code
| Key | Type | Unit | Meaning |
|---|---|---|---|
| `filament_change_extrusion_role_gcode` | String |  | Change extrusion role G-code (filament): This G-code is inserted when the extrusion role is changed for the active filament. |
| `filament_end_gcode` | String |  | End G-code: Add end G-code when finishing the printing of this filament. |
| `filament_start_gcode` | String |  | Start G-code: G-code added when the printer starts using this filament |

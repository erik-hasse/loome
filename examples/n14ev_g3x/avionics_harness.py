from examples.n14ev_g3x.disconnects import (
    left_wing_handshake,
    left_wing_root,
    right_wing_handshake,
    right_wing_root_a,
    right_wing_root_b,
)
from examples.n14ev_g3x.lights import (
    cabin_lights,
    left_7_stars,
    left_pos_strobe,
    master_caution,
    master_warning,
    right_7_stars,
    right_pos_strobe,
    tail_light,
)
from examples.n14ev_g3x.lrus import (
    co2_sensor,
    copilot_lemo,
    copilot_stick,
    elt,
    engine,
    flap_motor,
    flyleds_controller,
    g5,
    gad27,
    gad29,
    gap26,
    gdl51r,
    gdu460_config,
    gea24,
    gma245,
    gmc507,
    gmu11,
    gsa28_pitch,
    gsa28_roll,
    gsa28_yaw,
    gsu25,
    gtn650_config,
    gtn650_fan,
    gtn650xi,
    gtp59,
    gtr20,
    gtx45r,
    gtx_usb_config,
    mfd,
    music_in,
    pfd,
    pilot_lemo,
    pilot_stick,
    pitch_trim,
    roll_trim,
    sds_ecu,
)
from examples.n14ev_g3x.power import (
    avionics_block_1,
    avionics_block_2,
    avionics_block_3,
    gnd,
    left_wing_gnd,
    main_block,
    right_wing_gnd,
)
from examples.n14ev_g3x.sensors import fuel_pressure, left_fuel, manifold_pressure, oil_pressure, oil_temp, right_fuel
from examples.n14ev_g3x.switches import (
    backlight_rheo,
    cabin_light_rheo,
    flaps,
    landing_light_switch,
    nav_strobe_switch,
    pitot_heat_switch,
    toga,
    wig_wag,
)
from loome import CanBusLine, Fuse, Harness, Shield, System

with System("AD"):
    with gsu25.J251 as c:
        c.ground >> gnd
        c.aircraft_power_1 >> avionics_block_1.GSU25
        c.aircraft_power_2 >> avionics_block_2.GSU25
        (c.rs232 >> pfd.P4601.rs232).notes("Not Configured")

    with gsu25.J252 as c:
        with Shield(drain="block", drain_remote="block", marked=False):
            c.oat_probe_power >> gtp59.oat_probe_power
            c.oat_probe_high >> gtp59.oat_probe_sense
            c.oat_probe_low >> gtp59.oat_probe_low
        c.rs232_3 >> gtx45r.P3251.rs232_1

    with gmu11.J111 as c:
        c.aircraft_power_1 >> avionics_block_1.GMU11
        c.aircraft_power_2 >> avionics_block_2.GMU11
        c.ground >> gnd

    (pitot_heat_switch.com >> main_block.pitot_heat).gauge(14)
    (pitot_heat_switch.no >> gap26.power).gauge(14).color("R")
    (gap26.ground >> gnd).gauge(14)
    gea24.J244.discrete_in_4 >> gap26.signal

with System("AP"):
    with gsa28_roll.J281 as c:
        c.ground >> gnd
        c.power >> avionics_block_3.GSA28_roll

    with gsa28_pitch.J281 as c:
        c.ground >> gnd
        c.power >> avionics_block_3.GSA28_pitch

    with gsa28_yaw.J281 as c:
        c.ground >> gnd
        c.power >> avionics_block_3.GSA28_yaw

    with gmc507.J7001 as c:
        c.aircraft_power_1 >> avionics_block_1.GMC507
        c.aircraft_power_2 >> avionics_block_2.GMC507
        c.ground >> gnd
        c.remote_go_around >> toga.no2

    pilot_stick.ap_disconnect >> copilot_stick.ap_disconnect
    copilot_stick.ap_disconnect >> gsa28_pitch.J281.disconnect
    gsa28_pitch.J281.disconnect >> gsa28_yaw.J281.disconnect
    gsa28_yaw.J281.disconnect >> gsa28_roll.J281.disconnect

    (toga.no1 >> gtn650xi.P1001[37]).notes("Reconfigure to Remote Go Around")
    (toga.com1 >> toga.com2).color("B")
    toga.com1 >> gnd

with System("AUD"):
    with gdl51r as c:
        c.aircraft_power >> avionics_block_3.GDL51R
        c.ground >> gnd

        c.rs232_1 >> pfd.P4602.rs232_1
        c.rs232_2 >> mfd.P4602.rs232_4

    with gdl51r as c, Shield(drain_remote="block"):
        c.music_out_left >> gma245.J2402.music_2_in_left
        c.music_out_right >> gma245.J2402.music_2_in_right
        c.music_out_common >> gma245.J2402.music_2_in_low

    with gma245.P2401 as c:
        with Shield(drain="block"):
            c.pilot_mic_key_in >> pilot_stick.push_to_talk
            c.pilot_mic_audio_in_high >> pilot_lemo.mic_high
            c.pilot_mic_audio_in_low >> pilot_lemo.mic_low
        with Shield(drain="block"):
            c.alert_3_4_aux_3_audio_in_low >> gtn650xi.P1001.audio_out_lo
            c.alert_4_audio_in_high >> gtn650xi.P1001.audio_out_hi
        with Shield(drain="block"):
            c.alert_1_audio_in_high >> pfd.P4602.mono_audio_out_high
            c.alert_1_audio_in_low >> pfd.P4602.mono_audio_out_low

    with gma245.J2402 as c:
        with Shield(drain="block"):
            c.pilot_headset_audio_out_left >> pilot_lemo.audio_left
            c.pilot_headset_audio_out_right >> pilot_lemo.audio_right
            c.pilot_headset_audio_out_low >> pilot_lemo.ground

        with Shield(drain="block"):
            c.copilot_headset_audio_out_left >> copilot_lemo.audio_left
            c.copilot_headset_audio_out_right >> copilot_lemo.audio_right
            c.copilot_headset_audio_out_low >> copilot_lemo.ground

        with Shield(drain="block"):
            c.copilot_mic_key_in >> copilot_stick.push_to_talk
            c.copilot_mic_audio_in_high >> copilot_lemo.mic_high
            c.copilot_mic_audio_in_low >> copilot_lemo.mic_low

        with Shield(drain="block"):
            c.music_1_in_left >> music_in.tip
            c.music_1_in_right >> music_in.ring
            c.music_1_in_low >> music_in.sleeve

        c.aircraft_power_a >> avionics_block_3.GMA245
        c.aircraft_power_b >> avionics_block_3.GMA245
        c.ground_a >> gnd
        c.ground_b >> gnd

        c.com_swap >> pilot_stick.com_swap
        c.com_swap >> copilot_stick.com_swap

        c.play_key >> pilot_stick.replay
        c.play_key >> copilot_stick.replay


with System("COM"):
    with gma245.P2401 as c:
        with Shield(drain="block"):
            c.com_1_audio_in_high >> gtn650xi.P1003.com_audio_hi
            c.com_1_audio_low >> gtn650xi.P1003.com_audio_lo

        with Shield(drain="block"):
            c.com_1_audio_low >> gtn650xi.P1003.mic_audio_in_lo
            c.com_1_mic_audio_out_high >> gtn650xi.P1003.com_mic_1_audio_in_hi
            c.com_1_mic_key_out >> gtn650xi.P1003.com_mic_1_key
        c.com_1_mic_key_out >> gtr20.J2001.tx_interlock_in

        with Shield(drain="block"):
            c.com_2_audio_in_high >> gtr20.J2001.receiver_out_high
            c.com_2_audio_low >> gtr20.J2001.receiver_audio_low

        with Shield(drain="block"):
            c.com_2_audio_low >> gtr20.J2001.pilot_mic_low
            c.com_2_mic_audio_out_high >> gtr20.J2001.pilot_mic_in
            c.com_2_mic_key_out >> gtr20.J2001.pilot_ptt

    with gtr20.J2001 as c:
        (c.ground >> gnd).gauge(18)
        (c.aircraft_power >> avionics_block_3.GTR20).gauge(18)

    with gtn650xi.P1003 as c:
        c.aircraft_power_a >> avionics_block_3.GTN650_com
        c.aircraft_power_b >> avionics_block_3.GTN650_com
        c.aircraft_power_c >> avionics_block_3.GTN650_com

        c.aircraft_gnd_a >> gnd
        c.aircraft_gnd_b >> gnd
        c.aircraft_gnd_c >> gnd

    with gad27.J271 as c:
        c.discrete_in_7 >> pilot_stick.frequency_swap
        c.discrete_in_7 >> copilot_stick.frequency_swap

with System("NAV"):
    with gma245.P2401 as c:
        with Shield(drain="block"):
            c.nav_1_audio_in_high >> gtn650xi.P1004.vor_loc_audio_out_hi
            c.nav_1_audio_in_low >> gtn650xi.P1004.vor_loc_audio_out_lo

    with gtn650xi.P1004 as c:
        c.aircraft_power_a >> avionics_block_3.GTN650_nav
        c.aircraft_power_b >> avionics_block_3.GTN650_nav
        c.aircraft_gnd_c >> gnd
        c.aircraft_gnd_d >> gnd
        c.aircraft_gnd_e >> gnd

        c.vor_ils_arinc_429_out >> gad29.J292.arinc_rx_2

    with gtn650xi.P1001 as c:
        c.aircraft_power_a >> avionics_block_3.GTN650_nav
        c.aircraft_power_b >> avionics_block_3.GTN650_nav


with System("FCTL"):
    with gsa28_roll.J281 as c:
        c.trim_in_1 >> gad27.J272.roll_trim_out_1
        c.trim_in_2 >> gad27.J272.roll_trim_out_2
        with Shield(drain="block", drain_remote="ground"):
            c.trim_out_1 >> roll_trim.trim_1
            c.trim_out_2 >> roll_trim.trim_2

    with gsa28_pitch.J281 as c:
        c.trim_in_1 >> gad27.J272.pitch_trim_out_1
        c.trim_in_2 >> gad27.J272.pitch_trim_out_2
        with Shield(drain="block", drain_remote="ground"):
            c.trim_out_1 >> pitch_trim.trim_1
            c.trim_out_2 >> pitch_trim.trim_2

    with gad27.J271 as c:
        c.aircraft_power >> avionics_block_1.GAD27
        c.ground >> gnd
        c.flap_up_1 >> flaps.up
        c.flap_down_1 >> flaps.down
        c.pilot_pitch_trim_up >> pilot_stick.trim_up
        c.pilot_pitch_trim_down >> pilot_stick.trim_down
        c.pilot_roll_trim_left >> pilot_stick.trim_left
        c.pilot_roll_trim_right >> pilot_stick.trim_right
        c.copilot_pitch_trim_up >> copilot_stick.trim_up
        c.copilot_pitch_trim_down >> copilot_stick.trim_down
        c.copilot_roll_trim_left >> copilot_stick.trim_left
        c.copilot_roll_trim_right >> copilot_stick.trim_right

    with gad27.J272 as c:
        c.pitch_trim_power_gnd >> gnd
        c.roll_trim_power_gnd >> gnd

    with gad27.TB273 as c:
        c.keep_alive_power_in >> avionics_block_2.GAD27
        c.keep_alive_power_out >> gad27.J272.pitch_trim_power_in
        c.keep_alive_power_out >> gad27.J272.roll_trim_power_in

        (c.flap_power_in >> main_block.flaps).gauge(18)
        (c.flap_power_gnd >> gnd).gauge(18)
        (c.flap_power_out_1 >> flap_motor.extend).gauge(18)
        (c.flap_power_out_2 >> flap_motor.retract).gauge(18)

    with gea24.J244 as c:
        (c.gp1 >> pitch_trim.position).drain()
        (c.gp2 >> roll_trim.position).drain()
        (c.gp3 >> flap_motor.position).drain()

    flaps.com >> gnd

with System("LGHT"):
    with gad27.J271 as c:
        landing_light_switch.com2 >> gnd
        landing_light_switch.com1 >> main_block.taxi_lights
        (landing_light_switch.no1 >> left_7_stars.taxi).gauge(20).color("R")
        (landing_light_switch.no1 >> right_7_stars.taxi).gauge(20).color("R")

        c.light_1_switch >> landing_light_switch.no2
        c.light_2_switch >> landing_light_switch.no2
        c.alternating_flash_on >> wig_wag.no

    with gad27.TB273 as c:
        (c.light_1_output >> left_7_stars.landing).gauge(14).color("R")
        (c.light_2_output >> right_7_stars.landing).gauge(14).color("R")
        (c.light_1_power >> main_block.landing_lights).gauge(18)
        (c.light_2_power >> main_block.landing_lights).gauge(18)

    nav_strobe_switch.com1 >> main_block.nav_lights
    nav_strobe_switch.com2 >> main_block.strobe_lights

    with flyleds_controller as c:
        c.ground >> gnd
        with Shield(drain=c.left_shield, drain_remote=left_pos_strobe.position_neg, return_path=True):
            c.left_strobe_neg >> left_pos_strobe.strobe_neg
            c.left_strobe_pos >> left_pos_strobe.strobe_pos
            c.left_position_pos >> left_pos_strobe.position_pos

        with Shield(drain=c.tail_shield):
            c.tail_pos >> tail_light.power
            c.tail_neg >> tail_light.ground

        with Shield(drain=c.right_shield, drain_remote=right_pos_strobe.position_neg, return_path=True):
            c.right_strobe_neg >> right_pos_strobe.strobe_neg
            c.right_strobe_pos >> right_pos_strobe.strobe_pos
            c.right_position_pos >> right_pos_strobe.position_pos

        c.strobe_12v_in >> nav_strobe_switch.no1
        c.position_12v_in >> nav_strobe_switch.no2

    (left_7_stars.ground >> left_wing_gnd).gauge(14)
    (right_7_stars.ground >> right_wing_gnd).gauge(14)
    wig_wag.com >> gnd

with System("CAB"):
    with gma245.J2402 as c:
        c.lighting_bus_high >> c.lighting_bus_14v_high_28v_low
        c.lighting_bus_low.local_ground()

    with gad27.J271 as c:
        c.output_12v >> backlight_rheo.power
        c.lighting_bus_gnd >> backlight_rheo.ground
        c.lighting_control_in_1 >> backlight_rheo.out

        c.output_12v >> cabin_light_rheo.power
        c.lighting_bus_gnd >> cabin_light_rheo.ground
        c.lighting_control_in_2 >> cabin_light_rheo.out

        c.pwm_lighting_1 >> cabin_lights.power

    gad27.J271.dc_lighting_1 >> mfd.P4602.lighting_bus_high_14V
    mfd.P4602.lighting_bus_high_14V >> pfd.P4602.lighting_bus_high_14V
    pfd.P4602.lighting_bus_high_14V >> gtn650xi.P1001.lighting_bus_1_hi
    gtn650xi.P1001.lighting_bus_1_hi >> gmc507.J7001.lighting_bus_high
    gmc507.J7001.lighting_bus_high >> gma245.J2402.lighting_bus_high
    gtn650xi.P1001.lighting_bus_1_lo.local_ground()
    cabin_lights.ground >> gnd
    master_warning.ground >> gnd
    master_caution.ground >> gnd

with System("POW"):
    # c.discrete_in_1 >> alt_regulator
    # c.discrete_in_2 >> monkworkz_active
    pass


with System("ADSB"):
    with gtx45r.P3251 as c:
        c.power_config.local_ground()
        c.ground_1 >> gnd
        c.ground_2 >> gnd
        c.power_control.local_ground()

        c.aircraft_power_1a >> avionics_block_1.GTX45R
        c.aircraft_power_1b >> avionics_block_1.GTX45R
        c.aircraft_power_2a >> avionics_block_2.GTX45R
        c.aircraft_power_2b >> avionics_block_2.GTX45R

        c.usb_vbus_power >> gtx_usb_config.power
        c.usb_ground >> gtx_usb_config.ground
        c.usb_data_high >> gtx_usb_config.data_high
        c.usb_data_low >> gtx_usb_config.data_low

        (c.rs232_2 >> pfd.P4602.rs232_3).notes("Connext Format 4, 115200 baud")

    (gtx45r.P3252.rs232_4 >> mfd.P4602.rs232_2).notes("Connext Format 4, 115200 baud")

with System("GPS"):
    (gtx45r.P3251.rs232_3 >> gtn650xi.P1001.rs232_4).notes("ADS-B+ GPS")

    with gtx45r.P3252 as c:
        c.hsdb_1 >> gtn650xi.P1002.hsdb_1

    with gtn650xi.P1001 as c:
        c.config_module_power >> gtn650_config.power
        c.config_module_gnd >> gtn650_config.ground
        c.config_module_data >> gtn650_config.data
        c.config_module_clock >> gtn650_config.clock

        (c.arinc_429_in_1 >> gad29.J292.arinc_tx_1_1).notes("GDU Format 2")
        (c.arinc_429_out_1 >> gad29.J292.arinc_rx_1).notes("Low + Garmin 429, SDI - LNAV1")

        (c.rs232_2 >> pfd.P4602.rs232_4).notes("Input & Output Connext Format 2, 38400 baud")
        (c.rs232_3 >> pfd.P4602.rs232_5).notes("Input & Output MapMX Format 2")

        c.fan >> gtn650_fan.control
        c.aircraft_gnd_a >> gnd
        c.aircraft_gnd_b >> gnd

    with gad29.J291 as c:
        c.aircraft_power_1 >> avionics_block_1.GAD29
        c.aircraft_power_2 >> avionics_block_2.GAD29
        c.ground >> gnd

with System("EFIS"):
    with pfd.P4602 as c:
        c.ground_1 >> gnd
        c.aircraft_power_1 >> avionics_block_1.PFD
        c.aircraft_power_2 >> avionics_block_2.PFD

        c.config_module_power_out >> gdu460_config.power
        c.config_module_ground >> gdu460_config.ground
        c.config_module_data >> gdu460_config.data
        c.config_module_clock >> gdu460_config.clock

    with mfd.P4602 as c:
        c.ground_1 >> gnd
        c.aircraft_power_1 >> avionics_block_1.MFD
        c.aircraft_power_2 >> avionics_block_2.MFD

with System("EIS"):
    (mfd.P4602.rs232_1 >> gea24.J241.rs232).ground(False)

    with gea24.J241 as c:
        c.ground >> gnd
        c.aircraft_power_1 >> avionics_block_1.GEA24
        c.aircraft_power_2 >> avionics_block_2.GEA24

    with gea24.J242 as c:
        c.egt1 >> engine.Cylinder1.egt
        c.cht1 >> engine.Cylinder1.cht
        c.egt2 >> engine.Cylinder2.egt
        c.cht2 >> engine.Cylinder2.cht
        c.egt3 >> engine.Cylinder3.egt
        c.cht3 >> engine.Cylinder3.cht
        c.egt4 >> engine.Cylinder4.egt
        c.cht4 >> engine.Cylinder4.cht

    with gea24.J243 as c:
        (c.fuel_pressure_5v >> fuel_pressure.gpio).drain()
        with Shield(drain="block", drain_remote="block"):
            (c.rpm_1.signal >> sds_ecu.DB25.tach_5v).notes("EM-6: 5V tach, 2 pulses/rev (4 cylinder)")
        (c.oil_pressure_5v >> oil_pressure.gpio).drain()
        (c.manifold_pressure_5v >> manifold_pressure.gpio).drain()
        with Shield(drain="block", drain_remote="block"):
            (c.fuel_flow.signal >> sds_ecu.Molex16.fuel_flow).notes(
                "EM-6: configure fuel pulse output; Garmin K-factor 28,500; calibrate before use"
            )

        with Shield(drain="block"):
            c.oil_temp_high >> oil_temp.high
            c.oil_temp_low >> oil_temp.low

        c.shunt_1_high >> Fuse("Alternator Side", amps=1)
        c.shunt_1_low >> Fuse("Load Side", amps=1)

        with Shield(drain="block"):
            c.gp_5v_out >> co2_sensor.power
            c.gp6_high >> co2_sensor.signal
            c.gp_gnd_1 >> co2_sensor.ground

        c.gp6_low.local_ground()

    with gea24.J244 as c:
        c.fuel_quantity_1.signal >> left_fuel.power
        c.fuel_quantity_2.signal >> right_fuel.power

        c.volts_1 >> Fuse("Main Bus", amps=1)
        c.volts_2 >> Fuse("Engine Bus", amps=1)

        c.discrete_out_1 >> master_warning.power
        c.discrete_out_2 >> master_caution.power


with System("EMR"):
    with g5.J51 as c:
        c.ground >> gnd
        (c.aircraft_power_1 >> avionics_block_1.G5).notes("Lightning Protection Module")
        c.aircraft_power_2 >> avionics_block_2.G5
        c.can.note("Lightning Protection Module")

    with elt.DIN as c:
        with Shield(drain_remote="block"):
            c.aircraft_power >> avionics_block_3.elt
            c.ground >> gnd
            c.gps_rx >> gtn650xi.P1001.rs232_1.tx

        # TODO: c.test

can_bus = CanBusLine(
    name="CAN Bus",
    devices=[
        gmu11.J111,
        gsa28_roll.J281,
        mfd.P4602,
        gad29.J291,
        gtr20.J2001,
        g5.J51,
        gmc507.J7001,
        gma245.P2401,
        pfd.P4602,
        gea24.J241,
        gad27.J271,
        gsu25.J251,
        gsa28_pitch.J281,
        gsa28_yaw.J281,
    ],
)


harness = Harness(
    "Avionics Harness",
    length_unit="in",
    default_system=None,
    components=[
        gsu25,
        gtp59,
        gmu11,
        gsa28_roll,
        gmc507,
        gsa28_pitch,
        toga,
        gsa28_yaw,
        gdl51r,
        gma245,
        pilot_lemo,
        copilot_lemo,
        gtr20,
        gad27,
        landing_light_switch,
        flap_motor,
        roll_trim,
        pitch_trim,
        gap26,
        gtx45r,
        gtn650xi,
        gad29,
        pfd,
        mfd,
        g5,
        gea24,
        elt,
        flyleds_controller,
    ],
    disconnects=[
        left_wing_root,
        left_wing_handshake,
        right_wing_handshake,
        right_wing_root_a,
        right_wing_root_b,
    ],
    can_buses=[can_bus],
)

# The main CAN device order is captured above. Bundle attachments are pending.
for connector in (
    gmu11.J111,
    gsa28_roll.J281,
    mfd.P4602,
    gad29.J291,
    gtr20.J2001,
    g5.J51,
    gmc507.J7001,
    gma245.P2401,
    pfd.P4602,
    gea24.J241,
    gad27.J271,
    gsu25.J251,
    gsa28_pitch.J281,
    gsa28_yaw.J281,
):
    harness.acknowledge_can_topology(connector, bus=can_bus, reason="Main CAN bundle routing is pending.")

for connector in (pfd.P4601, mfd.P4601):
    harness.acknowledge_can_topology(connector, reason="The display's main CAN connection is on P4602.")

harness.acknowledge_can_topology(gea24.J244, reason="The engine monitor's main CAN connection is on J241.")

"""Tests für Ladekontext und Abwesenheits-Prognose (charging_schedule)."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from optimizer import charging_context as cc


def _eauto_consumer(*, forecast_when_absent: bool = True) -> dict:
    return {
        "id": "eauto",
        "name": "E-Auto",
        "nominal_power_kw": 3.5,
        "daily_target_source": "loxone",
        "charging_schedule": {
            "enabled": True,
            "forecast_when_absent": forecast_when_absent,
            "target_soc_percent": 100.0,
            "charging_efficiency": 0.90,
            "weekday": {
                "car_available_from_hour": 19,
                "ready_by_hour": 7,
                "daily_rest_soc": 20.0,
            },
            "weekend": {
                "car_available_from_hour": 18,
                "ready_by_hour": 10,
                "daily_rest_soc": 40.0,
            },
            "loxone": {
                "soc_at_plug_in_name": "Rest-SOC",
            },
        },
        "ehal_bindings": {
            "sens_evcs_connected": "Ernie_EAuto_Da",
            "get_evcs_ready_by_time": "Ernie_EAuto_FertigUm",
            "sens_evcs_soc_act": "Ernie-SOC-Ist-EAuto",
            "sens_evcs_bat_capacity": "Batteriekapazität_E-Auto",
        },
    }


def _patch_eauto_capacity():
    return patch.object(
        cc.ehal_live, "resolve_consumer_battery_capacity_kwh", return_value=16.0
    )


def _hour_matrix(start: datetime, hours: int = 24) -> list:
    return [
        {
            "slot_datetime": start + timedelta(hours=i),
            "hour": (start + timedelta(hours=i)).hour,
        }
        for i in range(hours)
    ]


class TestAbsentAvailability:
  def test_next_scheduled_weekday_before_arrival(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)  # Montag
      assert cc.next_scheduled_availability(horizon, consumer) == datetime(2026, 6, 22, 19, 0)

  def test_resolve_absent_same_day_past_slot_uses_next_scheduled(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 21, 0)
      with patch.object(cc, "_loxone_ready_raw", return_value=None):
          assert cc.resolve_absent_availability(
              horizon, consumer
          ) == cc.next_scheduled_availability(horizon, consumer)

  def test_resolve_absent_overnight_window_still_returns_horizon(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 23, 6, 0)  # Dienstag vor ready_by_hour, Fenster von Montag noch offen
      with patch.object(cc, "_loxone_ready_raw", return_value=None):
          assert cc.resolve_absent_availability(horizon, consumer) == horizon

  def test_resolve_absent_after_overnight_ready_by_uses_next_scheduled(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 23, 9, 0)  # nach ready_by_hour 7
      with patch.object(cc, "_loxone_ready_raw", return_value="Morgen, 11:00"):
          assert cc.resolve_absent_availability(
              horizon, consumer
          ) == cc.next_scheduled_availability(horizon, consumer)

  def test_resolve_absent_keeps_open_cycle_after_brief_unplug(self):
      """Dump 20260808: short unplug before same-day FertigUm must not jump to next evening."""
      consumer = _eauto_consumer()
      consumer["charging_schedule"]["weekday"]["car_available_from_hour"] = 18
      consumer["charging_schedule"]["weekend"]["car_available_from_hour"] = 20
      consumer["charging_schedule"]["weekday"]["ready_by_hour"] = 7
      consumer["charging_schedule"]["weekend"]["ready_by_hour"] = 12
      horizon = datetime(2026, 8, 8, 10, 0)  # Saturday after weekday ready_by 07:00
      open_deadline = datetime(2026, 8, 8, 13, 0)
      with patch.object(cc, "_loxone_ready_raw", return_value=None):
          assert (
              cc.resolve_absent_availability(
                  horizon,
                  consumer,
                  ready_raw=open_deadline.timestamp(),
                  open_cycle_deadline=open_deadline,
              )
              == horizon
          )

  def test_resolve_absent_ignores_open_cycle_when_fertig_um_next_day(self):
      """Prod 2026-09-29: next-morning FertigUm latch must not plan EV charge midday."""
      consumer = _eauto_consumer()
      consumer["charging_schedule"]["weekday"]["car_available_from_hour"] = 18
      consumer["charging_schedule"]["weekday"]["ready_by_hour"] = 7
      horizon = datetime(2026, 9, 29, 13, 0)
      open_deadline = datetime(2026, 9, 30, 6, 15)
      with patch.object(cc, "_loxone_ready_raw", return_value=None):
          assert cc.resolve_absent_availability(
              horizon,
              consumer,
              ready_raw=open_deadline.timestamp(),
              open_cycle_deadline=open_deadline,
          ) == datetime(2026, 9, 29, 18, 0)

  def test_resolve_absent_with_timezone_aware_horizon(self):
      from zoneinfo import ZoneInfo

      consumer = _eauto_consumer()
      tz = ZoneInfo("Europe/Vienna")
      horizon = datetime(2026, 6, 23, 6, 0, tzinfo=tz)
      with patch.object(cc, "_loxone_ready_raw", return_value=None):
          result = cc.resolve_absent_availability(horizon, consumer)
      assert result == horizon
      assert result.tzinfo == tz

  def test_charging_deadline_after_weekday_arrival(self):
      consumer = _eauto_consumer()
      arrival = datetime(2026, 6, 22, 19, 0)
      assert cc.charging_deadline_after(arrival, consumer) == datetime(2026, 6, 23, 7, 0)


class TestLateReturnAvailableFrom:
  def test_keeps_future_config_slot_when_not_missed(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      scheduled = datetime(2026, 6, 22, 19, 0)
      deadline = datetime(2026, 6, 23, 7, 0)
      assert (
          cc.late_return_available_from(
              horizon,
              consumer,
              scheduled_from=scheduled,
              deadline=deadline,
              target_kwh=14.0,
              max_kw=3.5,
          )
          == scheduled
      )

  def test_missed_slot_uses_ready_at_minus_charge_minus_buffer(self):
      consumer = _eauto_consumer()
      consumer["charging_schedule"]["weekday"]["car_available_from_hour"] = 11
      horizon = datetime(2026, 7, 10, 11, 15)
      scheduled = datetime(2026, 7, 11, 10, 0)
      deadline = datetime(2026, 7, 11, 12, 0)
      assert cc._today_connect_slot_missed(horizon, consumer) is True
      expected = cc.latest_start_datetime(deadline, 14.0, 3.5) - timedelta(
          hours=cc.LATE_RETURN_CONNECT_BUFFER_H
      )
      assert (
          cc.late_return_available_from(
              horizon,
              consumer,
              scheduled_from=scheduled,
              deadline=deadline,
              target_kwh=14.0,
              max_kw=3.5,
          )
          == max(horizon, expected)
      )

  def test_schedule_after_deadline_uses_last_possible(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 23, 8, 0)
      scheduled = datetime(2026, 6, 23, 19, 0)
      deadline = datetime(2026, 6, 23, 16, 3)
      expected = cc.latest_start_datetime(deadline, 14.0, 3.5) - timedelta(
          hours=cc.LATE_RETURN_CONNECT_BUFFER_H
      )
      assert (
          cc.late_return_available_from(
              horizon,
              consumer,
              scheduled_from=scheduled,
              deadline=deadline,
              target_kwh=14.0,
              max_kw=3.5,
          )
          == max(horizon, expected)
      )

  def test_clamps_last_possible_to_horizon_when_already_past(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 23, 14, 0)
      scheduled = datetime(2026, 6, 23, 19, 0)
      deadline = datetime(2026, 6, 23, 16, 0)
      # Large energy need → last possible before horizon → clamp to now.
      assert (
          cc.late_return_available_from(
              horizon,
              consumer,
              scheduled_from=scheduled,
              deadline=deadline,
              target_kwh=50.0,
              max_kw=3.5,
          )
          == horizon
      )


class TestLoxoneAbsentForecast:
  def test_forecast_falls_back_to_config_ready_at_without_live(self):
      """No live FertigUm → config ready_by keeps the cycle active (no day skip)."""
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value=None
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["anticipated"] is True
      assert ctx["plugged_in"] is False
      assert ctx["available_from"] == datetime(2026, 6, 22, 19, 0)
      assert ctx["deadline"] == datetime(2026, 6, 23, 7, 0)
      assert ctx["connect_phase"] == cc.PHASE_BEFORE_ARRIVAL
      assert ctx["ready_at_source"] == cc.READY_AT_CONFIG
      assert "ReadyAt Config" in ctx["source_label"]

  def test_forecast_falls_back_to_config_ready_at_with_empty_live(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value=""
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["connect_phase"] == cc.PHASE_BEFORE_ARRIVAL
      assert ctx["ready_at_source"] == cc.READY_AT_CONFIG
      assert ctx["deadline"] == datetime(2026, 6, 23, 7, 0)

  def test_forecast_inactive_without_any_ready_at(self):
      consumer = _eauto_consumer()
      consumer["charging_schedule"]["weekday"]["ready_by_hour"] = None
      consumer["charging_schedule"]["weekend"]["ready_by_hour"] = None
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value=None
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is False
      assert ctx["connect_phase"] == cc.PHASE_INACTIVE
      assert ctx["target_kwh"] == 0.0

  def test_forecast_uses_loxone_fertig_um_when_absent(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value="Morgen, 16:03"
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["anticipated"] is True
      assert ctx["plugged_in"] is False
      assert ctx["available_from"] == datetime(2026, 6, 22, 19, 0)
      assert ctx["deadline"] == datetime(2026, 6, 23, 16, 3)
      assert ctx["use_time_window"] is False
      assert ctx["connect_phase"] == cc.PHASE_BEFORE_ARRIVAL
      assert ctx["ready_at_source"] == cc.READY_AT_LIVE
      assert "FertigUm Loxone" in ctx["source_label"]

  def test_forecast_timezone_aware_horizon(self):
      from zoneinfo import ZoneInfo

      consumer = _eauto_consumer()
      tz = ZoneInfo("Europe/Vienna")
      horizon = datetime(2026, 6, 22, 17, 0, tzinfo=tz)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value="Morgen, 16:03"
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["available_from"] == datetime(2026, 6, 22, 19, 0, tzinfo=tz)
      assert ctx["deadline"] == datetime(2026, 6, 23, 16, 3, tzinfo=tz)

  def test_late_return_with_loxone_fertig_um(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 23, 8, 0)
      deadline = datetime(2026, 6, 23, 16, 3)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value="Heute, 16:03"
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      # Next config arrival is after FertigUm → last-possible connect, stay active.
      assert ctx["active"] is True
      assert ctx["anticipated"] is True
      assert ctx["plugged_in"] is False
      assert ctx["deadline"] == deadline
      assert ctx["connect_phase"] == cc.PHASE_LATE_RETURN
      expected = cc.latest_start_datetime(
          deadline, ctx["target_kwh"], consumer["nominal_power_kw"]
      ) - timedelta(hours=cc.LATE_RETURN_CONNECT_BUFFER_H)
      assert ctx["available_from"] == max(horizon, expected)
      assert ctx["target_kwh"] > 0

  def test_late_return_with_config_ready_at_only(self):
      """Missed connect + no live FertigUm → late-return via config ready_by."""
      consumer = _eauto_consumer()
      consumer["charging_schedule"]["weekday"]["car_available_from_hour"] = 11
      consumer["charging_schedule"]["weekend"]["car_available_from_hour"] = 10
      horizon = datetime(2026, 7, 10, 11, 15)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value=None
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["connect_phase"] == cc.PHASE_LATE_RETURN
      assert ctx["ready_at_source"] == cc.READY_AT_CONFIG
      deadline = ctx["deadline"]
      # Friday, departure on Saturday: the weekend time counts.
      assert deadline == datetime(2026, 7, 11, 10, 0)
      expected = cc.latest_start_datetime(
          deadline, ctx["target_kwh"], consumer["nominal_power_kw"]
      ) - timedelta(hours=cc.LATE_RETURN_CONNECT_BUFFER_H)
      assert ctx["available_from"] == max(horizon, expected)
      assert ctx["available_from"] != datetime(2026, 7, 11, 10, 0)

  def test_before_arrival_does_not_open_available_from_now(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value="Morgen, 07:00"
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["connect_phase"] == cc.PHASE_BEFORE_ARRIVAL
      assert ctx["available_from"] == datetime(2026, 6, 22, 19, 0)
      assert ctx["available_from"] > horizon

  def test_absent_after_overnight_ready_by_waits_for_next_arrival(self):
      """Dump 091219: FertigUm 'Morgen' must not keep overnight open all morning."""
      consumer = _eauto_consumer()
      consumer["charging_schedule"]["weekday"]["car_available_from_hour"] = 18
      consumer["charging_schedule"]["weekend"]["car_available_from_hour"] = 18
      consumer["charging_schedule"]["weekday"]["ready_by_hour"] = 7
      consumer["charging_schedule"]["weekend"]["ready_by_hour"] = 7
      horizon = datetime(2026, 7, 31, 9, 0)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value="Morgen, 11:00"
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["anticipated"] is True
      assert ctx["plugged_in"] is False
      assert ctx["available_from"] == datetime(2026, 7, 31, 18, 0)
      assert ctx["deadline"] == datetime(2026, 8, 1, 11, 0)

  def test_forecast_same_day_past_slot_uses_last_possible_connect(self):
      consumer = _eauto_consumer()
      consumer["charging_schedule"]["weekday"]["car_available_from_hour"] = 11
      consumer["charging_schedule"]["weekend"]["car_available_from_hour"] = 10
      horizon = datetime(2026, 7, 10, 11, 15)
      deadline = datetime(2026, 7, 11, 12, 0)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), patch.object(
          cc.ehal_live, "fetch_ready_by_time", return_value="Morgen, 12:00"
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["anticipated"] is True
      assert ctx["deadline"] == deadline
      assert ctx["connect_phase"] == cc.PHASE_LATE_RETURN
      expected = cc.latest_start_datetime(
          deadline, ctx["target_kwh"], consumer["nominal_power_kw"]
      ) - timedelta(hours=cc.LATE_RETURN_CONNECT_BUFFER_H)
      assert ctx["available_from"] == max(horizon, expected)
      # Must not jump to the next calendar car_available_from.
      assert ctx["available_from"] != datetime(2026, 7, 11, 10, 0)

  def test_forecast_disabled_when_unplugged(self):
      consumer = _eauto_consumer(forecast_when_absent=False)
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc.ehal_live, "read_generic_value", return_value=0
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is False
      assert ctx["target_kwh"] == 0.0
      assert ctx["source_label"] == "loxone (nicht angeschlossen)"

  def test_plugged_in_unchanged(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc.ehal_live,
          "read_generic_value",
          side_effect=[1, 50.0, 50.0],
      ), patch.object(
          cc.ehal_live,
          "fetch_ready_by_time",
          return_value="Morgen, 07:00",
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["plugged_in"] is True
      assert ctx.get("anticipated") is None
      assert ctx["use_time_window"] is False
      assert ctx["deadline"] == datetime(2026, 6, 23, 7, 0)
      assert "angeschlossen" in ctx["source_label"]


class TestPluggedInChargeComplete:
  def test_plugged_in_full_soc_omits_fertig_um(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc, "loxone_reports_charge_complete", return_value=True
      ), patch.object(
          cc.ehal_live,
          "read_generic_value",
          return_value=1,
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is False
      assert ctx["plugged_in"] is True
      assert ctx["deadline"] is None
      assert ctx["target_kwh"] == 0.0
      assert "abgeschlossen" in ctx["source_label"]
      assert "FertigUm ignoriert" in ctx["source_label"]

  def test_config_path_plugged_in_full_soc_latches_complete(self):
      consumer = _eauto_consumer()
      consumer["daily_target_source"] = "config"
      matrix = [
          {
              "slot_datetime": datetime(2026, 6, 22, 17, 0),
              "hour": 17,
              "date": datetime(2026, 6, 22).date(),
          }
      ]
      with patch.object(
          cc, "loxone_reports_charge_complete", return_value=True
      ), patch.object(
          cc.ehal_live,
          "read_generic_value",
          return_value=1,
      ), patch.object(
          cc, "_loxone_ready_raw", return_value="Morgen, 07:00"
      ), _patch_eauto_capacity():
          ctx = cc.resolve_charging_context(
              consumer, matrix, None, logged_simulation=False
          )

      assert ctx["active"] is False
      assert ctx["plugged_in"] is True
      assert ctx["target_kwh"] == 0.0
      assert "abgeschlossen" in ctx["source_label"]

  def test_config_path_plugged_in_uses_ist_soc_not_daily_rest(self):
      """99% Ist-SOC must not plan a full charge from daily_rest_soc (e.g. 20%)."""
      consumer = _eauto_consumer()
      consumer["daily_target_source"] = "config"
      horizon = datetime(2026, 6, 22, 17, 0)
      matrix = _hour_matrix(horizon, 24)

      def _io(name: str):
          if name == "Ernie_EAuto_Da":
              return 1
          if name == "Ernie-SOC-Ist-EAuto":
              return 99.0
          return None

      with patch.object(
          cc.ehal_live, "read_generic_value", side_effect=_io
      ), patch.object(
          cc, "_loxone_ready_raw", return_value="Morgen, 07:00"
      ), _patch_eauto_capacity():
          ctx = cc.resolve_charging_context(
              consumer, matrix, None, logged_simulation=False
          )

      # From 99%→100% @ 16 kWh / 0.9 eff ≈ 0.178 kWh; daily_rest 20% would be ~14 kWh
      assert ctx["plugged_in"] is True
      assert ctx["active"] is True
      assert ctx["target_kwh"] == pytest.approx(0.178, abs=0.01)
      assert "Ist-SOC" in ctx["source_label"]
      assert ctx["target_kwh"] < 1.0

  def test_plug_cycle_fulfilled_disables_active_context(self):
      contexts = {
          "ev": {
              "active": True,
              "plugged_in": True,
              "deadline": datetime(2026, 6, 23, 7, 0),
              "target_kwh": 8.0,
          }
      }
      out = cc.apply_plug_cycle_fulfilled_contexts(contexts, {"ev": True})
      assert out["ev"]["active"] is False
      assert out["ev"]["target_kwh"] == 0.0
      assert "Plug-Zyklus erfüllt" in out["ev"]["source_label"]

  def test_plugged_in_needs_charge_keeps_fertig_um(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc, "loxone_reports_charge_complete", return_value=False
      ), patch.object(
          cc.ehal_live,
          "read_generic_value",
          side_effect=[1, 80.0, 50.0],
      ), patch.object(
          cc.ehal_live,
          "fetch_ready_by_time",
          return_value="Morgen, 07:00",
      ), _patch_eauto_capacity():
          ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert ctx["active"] is True
      assert ctx["plugged_in"] is True
      assert ctx["deadline"] == datetime(2026, 6, 23, 7, 0)
      assert ctx["target_kwh"] is not None
      assert ctx["target_kwh"] > 0

  def test_unplug_after_complete_reactivates_fertig_um(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 6, 22, 17, 0)
      with patch.object(
          cc, "loxone_reports_charge_complete", return_value=True
      ), patch.object(
          cc.ehal_live,
          "read_generic_value",
          return_value=1,
      ), _patch_eauto_capacity():
          plugged_ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert plugged_ctx["active"] is False
      assert plugged_ctx["deadline"] is None

      with patch.object(
          cc.ehal_live,
          "read_generic_value",
          return_value=0,
      ), patch.object(
          cc.ehal_live,
          "fetch_ready_by_time",
          return_value="Morgen, 16:03",
      ), _patch_eauto_capacity():
          absent_ctx = cc.fetch_loxone_charging_context(consumer, horizon)

      assert absent_ctx["active"] is True
      assert absent_ctx["anticipated"] is True
      assert absent_ctx["plugged_in"] is False
      assert absent_ctx["deadline"] == datetime(2026, 6, 23, 16, 3)
      assert "FertigUm Loxone" in absent_ctx["source_label"]


class TestEligibleIndices:
  def test_absent_forecast_blocks_hours_before_arrival(self):
      consumer = _eauto_consumer()
      start = datetime(2026, 6, 22, 17, 0)
      matrix = _hour_matrix(start, 24)
      ctx = {
          "active": True,
          "anticipated": True,
          "available_from": datetime(2026, 6, 22, 19, 0),
          "deadline": datetime(2026, 6, 23, 7, 0),
          "use_time_window": True,
      }
      eligible = cc.consumer_charging_eligible_indices(
          matrix, consumer, list(range(24)), ctx
      )
      eligible_hours = [matrix[i]["slot_datetime"].hour for i in eligible]
      assert 17 not in eligible_hours
      assert 18 not in eligible_hours
      assert 19 in eligible_hours
      assert 23 in eligible_hours
      assert 0 in eligible_hours
      assert 6 in eligible_hours
      assert 7 not in eligible_hours

  def test_late_return_skips_live_slot_keeps_future(self):
      consumer = _eauto_consumer()
      start = datetime(2026, 6, 22, 21, 0)
      matrix = _hour_matrix(start, 6)
      ctx = {
          "active": True,
          "anticipated": True,
          "plugged_in": False,
          "available_from": start,
          "deadline": datetime(2026, 6, 23, 7, 0),
          "use_time_window": True,
      }
      eligible = cc.consumer_charging_eligible_indices(
          matrix, consumer, list(range(6)), ctx
      )
      assert 0 not in eligible
      assert eligible[0] == 1
      assert len(eligible) == 5

  def test_anticipated_open_cycle_blocks_current_slot_only(self):
      consumer = _eauto_consumer()
      start = datetime(2026, 10, 17, 6, 0)
      matrix = _hour_matrix(start, 4)
      ctx = {
          "active": True,
          "anticipated": True,
          "plugged_in": False,
          "connect_phase": "open_cycle",
          "available_from": start,
          "deadline": datetime(2026, 10, 17, 13, 0),
          "use_time_window": False,
      }
      eligible = cc.consumer_charging_eligible_indices(
          matrix, consumer, list(range(4)), ctx
      )
      assert eligible == [1, 2, 3]

  def test_fertig_um_deadline_allows_midday_hours(self):
      consumer = _eauto_consumer()
      start = datetime(2026, 6, 22, 19, 0)
      matrix = _hour_matrix(start, 24)
      ctx = {
          "active": True,
          "anticipated": True,
          "available_from": datetime(2026, 6, 22, 19, 0),
          "deadline": datetime(2026, 6, 23, 16, 3),
          "use_time_window": False,
      }
      eligible = cc.consumer_charging_eligible_indices(
          matrix, consumer, list(range(24)), ctx
      )
      eligible_hours = [matrix[i]["slot_datetime"].hour for i in eligible]
      assert 10 in eligible_hours
      assert 14 in eligible_hours
      assert 15 in eligible_hours
      assert not any(
          matrix[i]["slot_datetime"] >= datetime(2026, 6, 23, 16, 3) for i in eligible
      )


class TestConfigPathFertigUm:
    def _config_consumer(self) -> dict:
        consumer = _eauto_consumer()
        consumer["daily_target_source"] = "config"
        return consumer

    def test_fertig_um_later_overrides_config_ready_by_hour(self):
        consumer = self._config_consumer()
        horizon = datetime(2026, 7, 16, 2, 0)
        matrix = _hour_matrix(horizon, 24)
        with patch.object(
            cc, "_loxone_ready_raw", return_value="Heute, 14:00"
        ), patch.object(
            cc.ehal_live, "read_generic_value", return_value=1
        ), _patch_eauto_capacity():
            ctx = cc.resolve_charging_context(
                consumer, matrix, None, logged_simulation=False
            )
        assert ctx["deadline"] == datetime(2026, 7, 16, 14, 0)
        assert ctx["use_time_window"] is False
        assert "FertigUm" in ctx["source_label"]
        assert ctx.get("plugged_in") is True
        eligible = cc.consumer_charging_eligible_indices(
            matrix, consumer, list(range(24)), ctx
        )
        hours = [matrix[i]["slot_datetime"].hour for i in eligible]
        assert 10 in hours
        assert 13 in hours
        assert 14 not in hours

    def test_without_fertig_um_keeps_config_window(self):
        consumer = self._config_consumer()
        horizon = datetime(2026, 7, 16, 2, 0)
        matrix = _hour_matrix(horizon, 24)
        with patch.object(cc, "_loxone_ready_raw", return_value=None), patch.object(
            cc.ehal_live, "read_generic_value", return_value=1
        ), _patch_eauto_capacity():
            ctx = cc.resolve_charging_context(
                consumer, matrix, None, logged_simulation=False
            )
        assert ctx["deadline"] == datetime(2026, 7, 16, 7, 0)
        assert ctx["use_time_window"] is True
        assert ctx.get("plugged_in") is True

    def test_unplugged_with_forecast_sets_anticipated(self):
        consumer = self._config_consumer()
        horizon = datetime(2026, 7, 20, 9, 30)
        matrix = _hour_matrix(horizon, 24)
        with patch.object(
            cc, "_loxone_ready_raw", return_value="Morgen, 08:45"
        ), patch.object(
            cc.ehal_live, "read_generic_value", return_value=0
        ), _patch_eauto_capacity():
            ctx = cc.resolve_charging_context(
                consumer, matrix, None, logged_simulation=False
            )
        assert ctx["active"] is True
        assert ctx.get("plugged_in") is False
        assert ctx.get("anticipated") is True
        assert cc.suppresses_live_charging_output(ctx) is True
        assert ctx["target_kwh"] > 0
        assert ctx["connect_phase"] == cc.PHASE_BEFORE_ARRIVAL
        assert ctx["ready_at_source"] == cc.READY_AT_LIVE

    def test_unplugged_config_ready_at_late_return_without_live(self):
        consumer = self._config_consumer()
        consumer["charging_schedule"]["weekday"]["car_available_from_hour"] = 8
        consumer["charging_schedule"]["weekend"]["car_available_from_hour"] = 8
        horizon = datetime(2026, 7, 20, 10, 0)
        matrix = _hour_matrix(horizon, 24)
        with patch.object(cc, "_loxone_ready_raw", return_value=None), patch.object(
            cc.ehal_live, "read_generic_value", return_value=0
        ), _patch_eauto_capacity():
            ctx = cc.resolve_charging_context(
                consumer, matrix, None, logged_simulation=False
            )
        assert ctx["active"] is True
        assert ctx["connect_phase"] == cc.PHASE_LATE_RETURN
        assert ctx["ready_at_source"] == cc.READY_AT_CONFIG
        assert ctx["use_time_window"] is False
        assert ctx["available_from"] >= horizon

    def test_unplugged_without_forecast_inactive(self):
        consumer = self._config_consumer()
        consumer["charging_schedule"]["forecast_when_absent"] = False
        horizon = datetime(2026, 7, 20, 9, 30)
        matrix = _hour_matrix(horizon, 24)
        with patch.object(
            cc.ehal_live, "read_generic_value", return_value=0
        ), _patch_eauto_capacity():
            ctx = cc.resolve_charging_context(
                consumer, matrix, None, logged_simulation=False
            )
        assert ctx["active"] is False
        assert ctx.get("plugged_in") is False
        assert ctx.get("target_kwh", 0) == 0


class TestConnectPrognosisPhases:
  def test_open_cycle_same_day_phase(self):
      consumer = _eauto_consumer()
      horizon = datetime(2026, 8, 8, 10, 0)
      open_deadline = datetime(2026, 8, 8, 13, 0)
      prog = cc.resolve_connect_prognosis(
          horizon,
          consumer,
          ready_raw=None,
          open_cycle_deadline=open_deadline,
          target_kwh=14.0,
          max_kw=3.5,
      )
      assert prog.phase == cc.PHASE_OPEN_CYCLE
      assert prog.available_from == horizon
      assert prog.deadline == open_deadline

  def test_open_cycle_next_day_not_forced(self):
      consumer = _eauto_consumer()
      consumer["charging_schedule"]["weekday"]["car_available_from_hour"] = 18
      horizon = datetime(2026, 9, 29, 13, 0)
      open_deadline = datetime(2026, 9, 30, 6, 15)
      prog = cc.resolve_connect_prognosis(
          horizon,
          consumer,
          ready_raw=open_deadline.timestamp(),
          open_cycle_deadline=open_deadline,
          target_kwh=14.0,
          max_kw=3.5,
      )
      assert prog.phase != cc.PHASE_OPEN_CYCLE
      assert prog.available_from == datetime(2026, 9, 29, 18, 0)


class TestParseLoxoneReadyByTime:
    def test_unix_float_from_special_state10(self):
        from integrations.loxone_client import LOXONE_EPOCH_TO_UNIX

        # Live Ladewecker sample: SpecialState10=555135300 → 2026-08-05 06:15 local
        unix = 555135300.0 + LOXONE_EPOCH_TO_UNIX
        from_dt = datetime(2026, 8, 4, 17, 0)
        assert cc.parse_loxone_ready_by_time(unix, from_dt) == datetime(2026, 8, 5, 6, 15)

    def test_unix_string_also_accepted(self):
        from integrations.loxone_client import LOXONE_EPOCH_TO_UNIX

        unix = 555135300.0 + LOXONE_EPOCH_TO_UNIX
        from_dt = datetime(2026, 8, 4, 17, 0)
        assert cc.parse_loxone_ready_by_time(str(unix), from_dt) == datetime(
            2026, 8, 5, 6, 15
        )

    def test_tna_text_backup_still_parses(self):
        from_dt = datetime(2026, 8, 4, 17, 0)
        assert cc.parse_loxone_ready_by_time("Morgen, 06:15", from_dt) == datetime(
            2026, 8, 5, 6, 15
        )

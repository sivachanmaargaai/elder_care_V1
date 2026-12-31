import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

/// Per-profile ABHA linking preferences stored locally as a preview until
/// live ABDM integration is enabled.
class AbhaProfileSettings {
  final bool gmailRecords;
  final bool selfAssessment;
  final bool heartRate;
  final bool stepCount;
  final bool bmi;
  final bool disconnectedLocally;

  const AbhaProfileSettings({
    this.gmailRecords = true,
    this.selfAssessment = true,
    this.heartRate = true,
    this.stepCount = true,
    this.bmi = true,
    this.disconnectedLocally = false,
  });

  AbhaProfileSettings copyWith({
    bool? gmailRecords,
    bool? selfAssessment,
    bool? heartRate,
    bool? stepCount,
    bool? bmi,
    bool? disconnectedLocally,
  }) => AbhaProfileSettings(
    gmailRecords: gmailRecords ?? this.gmailRecords,
    selfAssessment: selfAssessment ?? this.selfAssessment,
    heartRate: heartRate ?? this.heartRate,
    stepCount: stepCount ?? this.stepCount,
    bmi: bmi ?? this.bmi,
    disconnectedLocally: disconnectedLocally ?? this.disconnectedLocally,
  );

  Map<String, dynamic> toJson() => {
    'gmail_records': gmailRecords,
    'self_assessment': selfAssessment,
    'heart_rate': heartRate,
    'step_count': stepCount,
    'bmi': bmi,
    'disconnected_locally': disconnectedLocally,
  };

  factory AbhaProfileSettings.fromJson(Map<String, dynamic> json) =>
      AbhaProfileSettings(
        gmailRecords: json['gmail_records'] as bool? ?? true,
        selfAssessment: json['self_assessment'] as bool? ?? true,
        heartRate: json['heart_rate'] as bool? ?? true,
        stepCount: json['step_count'] as bool? ?? true,
        bmi: json['bmi'] as bool? ?? true,
        disconnectedLocally: json['disconnected_locally'] as bool? ?? false,
      );
}

class AbhaSettingsStore {
  static const _prefix = 'eldercare_abha_settings_';
  late final _prefs = SharedPreferencesAsync();

  Future<AbhaProfileSettings> load(String profileKey) async {
    try {
      final raw = await _prefs.getString('$_prefix$profileKey');
      if (raw == null || raw.isEmpty) return const AbhaProfileSettings();
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) {
        return AbhaProfileSettings.fromJson(decoded);
      }
    } catch (_) {
      // Fallback to defaults if local storage is unavailable.
    }
    return const AbhaProfileSettings();
  }

  Future<void> save(String profileKey, AbhaProfileSettings settings) async {
    try {
      await _prefs.setString(
        '$_prefix$profileKey',
        jsonEncode(settings.toJson()),
      );
    } catch (_) {
      // Keep updated toggles in memory for the current session.
    }
  }
}

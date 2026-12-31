import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import '../../../auth/data/repositories/auth_api_repository.dart';
import '../../domain/entities/care_models.dart';

class CareRequestException implements Exception {
  final String message;
  const CareRequestException(this.message);
  @override
  String toString() => message;
}

/// Authenticated REST client for `/api/v1/care/{patient_profile_id}/*`.
class CareApiRepository {
  final AuthApiRepository auth;

  const CareApiRepository(this.auth);

  Uri _careUri(String patientId, [String suffix = '']) {
    final encoded = Uri.encodeComponent(patientId);
    final base = suffix.isEmpty ? 'care/$encoded' : 'care/$encoded/$suffix';
    return Uri.parse(base);
  }

  Future<dynamic> _request(
    String method,
    String patientId, {
    String suffix = '',
    Map<String, dynamic>? body,
  }) async {
    try {
      final response = await auth.sendAuthenticated(
        (base, token) {
          final uri = base.resolve(_careUri(patientId, suffix).toString());
          final req = http.Request(method, uri)
            ..headers['Authorization'] = 'Bearer $token';
          if (body != null) {
            req.headers['Content-Type'] = 'application/json';
            req.body = jsonEncode(body);
          }
          return req;
        },
        timeout: const Duration(seconds: 25),
      );
      if (response.statusCode == 204) return null;
      final decoded = response.bodyBytes.isEmpty
          ? null
          : jsonDecode(utf8.decode(response.bodyBytes));
      if (response.statusCode < 200 || response.statusCode >= 300) {
        final retryAfter = int.tryParse(response.headers['retry-after'] ?? '');
        String detail = response.statusCode == 429 && retryAfter != null
            ? 'Too many care requests. Please wait $retryAfter seconds and try again.'
            : 'Care request failed (HTTP ${response.statusCode}).';
        if (decoded is Map && decoded['detail'] is String) {
          final rawDetail = (decoded['detail'] as String).trim();
          if (rawDetail.isNotEmpty) detail = rawDetail;
        }
        throw CareRequestException(detail);
      }
      return decoded;
    } on TimeoutException {
      throw const CareRequestException('Request timed out. Please try again.');
    } on http.ClientException {
      throw const CareRequestException(
        'Cannot reach the server. Check your connection and retry.',
      );
    } on FormatException {
      throw const CareRequestException('Unable to read server response.');
    }
  }

  Future<MemberCareData> fetchOverview(String patientId) async {
    final data = await _request('GET', patientId);
    if (data is! Map<String, dynamic>) {
      throw const CareRequestException('Invalid care overview response.');
    }
    return MemberCareData.fromApiJson(data);
  }

  Future<void> addMedicine(
    String patientId, {
    required String name,
    required String dosage,
    required String time,
  }) async {
    await _request(
      'POST',
      patientId,
      suffix: 'medicines',
      body: {
        'name': name.trim(),
        'dosage': dosage.trim(),
        'time_label': time.trim(),
      },
    );
  }

  Future<void> setMedicineStatus(
    String patientId,
    String medicineId,
    MedicineStatus status,
  ) async {
    await _request(
      'PATCH',
      patientId,
      suffix: 'medicines/${Uri.encodeComponent(medicineId)}',
      body: {'status': status.name},
    );
  }

  Future<void> deleteMedicine(String patientId, String medicineId) async {
    await _request(
      'DELETE',
      patientId,
      suffix: 'medicines/${Uri.encodeComponent(medicineId)}',
    );
  }

  Future<void> addAppointment(
    String patientId, {
    required String doctorName,
    required String hospital,
    required DateTime dateTime,
    required bool reminderEnabled,
  }) async {
    await _request(
      'POST',
      patientId,
      suffix: 'appointments',
      body: {
        'doctor_name': doctorName.trim(),
        'hospital': hospital.trim(),
        'scheduled_at': dateTime.toUtc().toIso8601String(),
        'reminder_enabled': reminderEnabled,
      },
    );
  }

  Future<void> toggleAppointmentReminder(
    String patientId,
    String appointmentId, {
    required bool reminderEnabled,
  }) async {
    await _request(
      'PATCH',
      patientId,
      suffix: 'appointments/${Uri.encodeComponent(appointmentId)}',
      body: {'reminder_enabled': reminderEnabled},
    );
  }

  Future<void> deleteAppointment(String patientId, String appointmentId) async {
    await _request(
      'DELETE',
      patientId,
      suffix: 'appointments/${Uri.encodeComponent(appointmentId)}',
    );
  }

  Future<void> addTask(
    String patientId, {
    required String title,
    required String category,
    required String target,
  }) async {
    await _request(
      'POST',
      patientId,
      suffix: 'tasks',
      body: {
        'title': title.trim(),
        'category': category,
        'target': target.trim(),
      },
    );
  }

  Future<void> setTaskCompleted(
    String patientId,
    String taskId, {
    required bool completed,
  }) async {
    await _request(
      'PATCH',
      patientId,
      suffix: 'tasks/${Uri.encodeComponent(taskId)}',
      body: {'completed': completed},
    );
  }

  Future<void> deleteTask(String patientId, String taskId) async {
    await _request(
      'DELETE',
      patientId,
      suffix: 'tasks/${Uri.encodeComponent(taskId)}',
    );
  }

  Future<void> addEmergencyContact(
    String patientId, {
    required String name,
    required String relation,
    required String phone,
  }) async {
    await _request(
      'POST',
      patientId,
      suffix: 'emergency-contacts',
      body: {
        'name': name.trim(),
        'relation': relation.trim(),
        'phone': phone.trim(),
      },
    );
  }

  Future<void> deleteEmergencyContact(
    String patientId,
    String contactId,
  ) async {
    await _request(
      'DELETE',
      patientId,
      suffix: 'emergency-contacts/${Uri.encodeComponent(contactId)}',
    );
  }

  Future<void> updateSafetySettings(
    String patientId, {
    bool? locationConsent,
    double? safeRadiusMeters,
    String? safeZoneLabel,
  }) async {
    final body = <String, dynamic>{
      'location_consent': ?locationConsent,
      'safe_radius_meters': ?safeRadiusMeters,
      'safe_zone_label': ?safeZoneLabel,
    };
    if (body.isEmpty) return;
    await _request('PATCH', patientId, suffix: 'safety-settings', body: body);
  }

  Future<void> logSosPreview(String patientId) async {
    await _request('POST', patientId, suffix: 'sos-preview');
  }
}

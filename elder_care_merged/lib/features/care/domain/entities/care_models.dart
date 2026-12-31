import 'package:flutter/material.dart';

enum MedicineStatus { pending, taken, skipped }

enum CareHistoryType { medicine, task, appointment, sos }

class CareMember {
  final String id;
  final String name;
  final String relationship;

  const CareMember({
    required this.id,
    required this.name,
    required this.relationship,
  });

  String get shortLabel {
    final first = name.trim().split(RegExp(r'\s+')).first;
    final lower = relationship.trim().toLowerCase();
    final rel = (lower == 'self' || lower == 'myself')
        ? 'You'
        : lower
              .replaceAll('_', ' ')
              .split(' ')
              .map(
                (w) => w.isEmpty ? w : '${w[0].toUpperCase()}${w.substring(1)}',
              )
              .join(' ');
    return '$first ($rel)';
  }
}

class MedicineReminder {
  final String id;
  final String name;
  final String dosage;
  final String time;
  final MedicineStatus status;

  const MedicineReminder({
    required this.id,
    required this.name,
    required this.dosage,
    required this.time,
    this.status = MedicineStatus.pending,
  });

  MedicineReminder copyWith({MedicineStatus? status}) => MedicineReminder(
    id: id,
    name: name,
    dosage: dosage,
    time: time,
    status: status ?? this.status,
  );

  factory MedicineReminder.fromJson(Map<String, dynamic> json) =>
      MedicineReminder(
        id: json['id'] as String,
        name: json['name'] as String,
        dosage: json['dosage'] as String? ?? '',
        time: json['time_label'] as String? ?? '9:00 AM',
        status: switch (json['status']) {
          'taken' => MedicineStatus.taken,
          'skipped' => MedicineStatus.skipped,
          _ => MedicineStatus.pending,
        },
      );
}

class DoctorAppointment {
  final String id;
  final String doctorName;
  final String hospital;
  final DateTime dateTime;
  final bool reminderEnabled;
  final String reminderLead;

  const DoctorAppointment({
    required this.id,
    required this.doctorName,
    required this.hospital,
    required this.dateTime,
    this.reminderEnabled = true,
    this.reminderLead = '1 hour before',
  });

  DoctorAppointment copyWith({bool? reminderEnabled}) => DoctorAppointment(
    id: id,
    doctorName: doctorName,
    hospital: hospital,
    dateTime: dateTime,
    reminderEnabled: reminderEnabled ?? this.reminderEnabled,
    reminderLead: reminderLead,
  );

  factory DoctorAppointment.fromJson(Map<String, dynamic> json) =>
      DoctorAppointment(
        id: json['id'] as String,
        doctorName: json['doctor_name'] as String,
        hospital: json['hospital'] as String? ?? 'Clinic',
        dateTime: DateTime.parse(json['scheduled_at'] as String).toLocal(),
        reminderEnabled: json['reminder_enabled'] as bool? ?? true,
        reminderLead: json['reminder_lead'] as String? ?? '1 hour before',
      );
}

class DailyCareTask {
  final String id;
  final String title;
  final String category;
  final String target;
  final bool completed;

  const DailyCareTask({
    required this.id,
    required this.title,
    required this.category,
    required this.target,
    this.completed = false,
  });

  DailyCareTask copyWith({bool? completed}) => DailyCareTask(
    id: id,
    title: title,
    category: category,
    target: target,
    completed: completed ?? this.completed,
  );

  factory DailyCareTask.fromJson(Map<String, dynamic> json) => DailyCareTask(
    id: json['id'] as String,
    title: json['title'] as String,
    category: json['category'] as String? ?? 'water',
    target: json['target'] as String? ?? '',
    completed: json['completed'] as bool? ?? false,
  );

  IconData get icon => switch (category.toLowerCase()) {
    'water' => Icons.water_drop_outlined,
    'walk' => Icons.directions_walk_rounded,
    'exercise' => Icons.fitness_center_rounded,
    'meals' => Icons.restaurant_outlined,
    'sleep' => Icons.bedtime_outlined,
    _ => Icons.check_circle_outline_rounded,
  };
}

class HealthMonitorMetric {
  final String label;
  final String value;
  final String unit;
  final String status;
  final DateTime recordedAt;
  final IconData icon;

  const HealthMonitorMetric({
    required this.label,
    required this.value,
    required this.unit,
    required this.status,
    required this.recordedAt,
    required this.icon,
  });
}

class EmergencyContact {
  final String id;
  final String name;
  final String relation;
  final String phone;

  const EmergencyContact({
    required this.id,
    required this.name,
    required this.relation,
    required this.phone,
  });

  factory EmergencyContact.fromJson(Map<String, dynamic> json) =>
      EmergencyContact(
        id: json['id'] as String,
        name: json['name'] as String,
        relation: json['relation'] as String? ?? 'Family',
        phone: json['phone'] as String,
      );
}

class CareHistoryEntry {
  final String id;
  final CareHistoryType type;
  final String title;
  final String detail;
  final DateTime timestamp;
  final String badge;

  const CareHistoryEntry({
    required this.id,
    required this.type,
    required this.title,
    required this.detail,
    required this.timestamp,
    required this.badge,
  });

  factory CareHistoryEntry.fromJson(Map<String, dynamic> json) =>
      CareHistoryEntry(
        id: json['id'] as String,
        type: switch (json['entry_type']) {
          'medicine' => CareHistoryType.medicine,
          'task' => CareHistoryType.task,
          'appointment' => CareHistoryType.appointment,
          'sos' => CareHistoryType.sos,
          _ => CareHistoryType.task,
        },
        title: json['title'] as String,
        detail: json['detail'] as String? ?? '',
        timestamp: DateTime.parse(json['recorded_at'] as String).toLocal(),
        badge: json['badge'] as String? ?? 'Logged',
      );
}

class MemberCareData {
  final List<MedicineReminder> medicines;
  final List<DoctorAppointment> appointments;
  final List<DailyCareTask> tasks;
  final List<HealthMonitorMetric> metrics;
  final bool deviceConnected;
  final String deviceLabel;
  final bool locationConsent;
  final double safeRadiusMeters;
  final String safeZoneLabel;
  final List<EmergencyContact> emergencyContacts;
  final List<CareHistoryEntry> history;

  const MemberCareData({
    this.medicines = const [],
    this.appointments = const [],
    this.tasks = const [],
    this.metrics = const [],
    this.deviceConnected = false,
    this.deviceLabel = 'No wearable connected',
    this.locationConsent = false,
    this.safeRadiusMeters = 500,
    this.safeZoneLabel = 'Home safe area',
    this.emergencyContacts = const [],
    this.history = const [],
  });

  factory MemberCareData.fromApiJson(Map<String, dynamic> json) {
    final safety = json['safety_settings'] as Map<String, dynamic>? ?? const {};
    return MemberCareData(
      medicines: [
        for (final item in (json['medicines'] as List? ?? const []))
          MedicineReminder.fromJson(Map<String, dynamic>.from(item as Map)),
      ],
      appointments: [
        for (final item in (json['appointments'] as List? ?? const []))
          DoctorAppointment.fromJson(Map<String, dynamic>.from(item as Map)),
      ],
      tasks: [
        for (final item in (json['tasks'] as List? ?? const []))
          DailyCareTask.fromJson(Map<String, dynamic>.from(item as Map)),
      ],
      emergencyContacts: [
        for (final item in (json['emergency_contacts'] as List? ?? const []))
          EmergencyContact.fromJson(Map<String, dynamic>.from(item as Map)),
      ],
      locationConsent: safety['location_consent'] as bool? ?? false,
      safeRadiusMeters:
          (safety['safe_radius_meters'] as num?)?.toDouble() ?? 500.0,
      safeZoneLabel:
          safety['safe_zone_label'] as String? ?? 'Home safe area',
      history: [
        for (final item in (json['history'] as List? ?? const []))
          CareHistoryEntry.fromJson(Map<String, dynamic>.from(item as Map)),
      ],
    );
  }

  MemberCareData copyWith({
    List<MedicineReminder>? medicines,
    List<DoctorAppointment>? appointments,
    List<DailyCareTask>? tasks,
    List<HealthMonitorMetric>? metrics,
    bool? deviceConnected,
    String? deviceLabel,
    bool? locationConsent,
    double? safeRadiusMeters,
    String? safeZoneLabel,
    List<EmergencyContact>? emergencyContacts,
    List<CareHistoryEntry>? history,
  }) => MemberCareData(
    medicines: medicines ?? this.medicines,
    appointments: appointments ?? this.appointments,
    tasks: tasks ?? this.tasks,
    metrics: metrics ?? this.metrics,
    deviceConnected: deviceConnected ?? this.deviceConnected,
    deviceLabel: deviceLabel ?? this.deviceLabel,
    locationConsent: locationConsent ?? this.locationConsent,
    safeRadiusMeters: safeRadiusMeters ?? this.safeRadiusMeters,
    safeZoneLabel: safeZoneLabel ?? this.safeZoneLabel,
    emergencyContacts: emergencyContacts ?? this.emergencyContacts,
    history: history ?? this.history,
  );
}

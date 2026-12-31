import '../../domain/entities/dashboard_data.dart';
import '../../domain/repositories/dashboard_repository.dart';

/// Shared deterministic profile key helpers so Dashboard and Care show
/// matching sample data for each family member.
String _normalizeRelationship(String? relationship) {
  final lower = (relationship ?? '').trim().toLowerCase();
  if (lower == 'myself' || lower == 'self' || lower == 'you') return 'self';
  if (lower.contains('father') || lower == 'dad' || lower == 'grandfather') {
    return 'father';
  }
  if (lower.contains('mother') || lower == 'mom' || lower == 'grandmother') {
    return 'mother';
  }
  if (lower.contains('spouse') || lower == 'wife' || lower == 'husband') {
    return 'spouse';
  }
  if (lower.contains('child') || lower == 'son' || lower == 'daughter') {
    return 'child';
  }
  return lower.isEmpty ? 'other' : lower;
}

int _seedOffset(String? profileKey, {int span = 7}) {
  if (profileKey == null || profileKey.isEmpty) return 0;
  var hash = 0;
  for (final code in profileKey.codeUnits) {
    hash = ((hash * 31) + code) & 0x7fffffff;
  }
  return hash % span;
}

String _profileTitle(String? name, String? relationship) {
  final trimmed = (name ?? '').trim();
  final rel = _normalizeRelationship(relationship);
  if (trimmed.isEmpty) {
    return switch (rel) {
      'father' => 'Father’s profile',
      'mother' => 'Mother’s profile',
      'self' => 'My profile',
      'spouse' => 'Spouse’s profile',
      'child' => 'Child’s profile',
      _ => 'Your care profiles',
    };
  }
  return '$trimmed’s profile';
}

({
  List<VitalReading> vitals,
  List<TrendReading> trend,
  List<CareTask> tasks,
}) _sampleDashboardFor({
  required String? profileKey,
  required String? relationship,
}) {
  final rel = _normalizeRelationship(relationship);
  final jitter = _seedOffset(profileKey, span: 5) - 2; // -2..+2

  switch (rel) {
    case 'father':
      final hr = 78 + (jitter.clamp(-1, 2));
      final sys = 128 + (jitter * 2);
      final dia = 84 + jitter;
      return (
        vitals: [
          (kind: VitalKind.heartRate, label: 'Heart Rate', value: '$hr', unit: 'bpm'),
          (kind: VitalKind.bloodPressure, label: 'Blood Pressure', value: '$sys/$dia', unit: 'mmHg'),
          (kind: VitalKind.temperature, label: 'Temperature', value: '97.2', unit: '°F'),
          (kind: VitalKind.oxygen, label: 'SpO₂', value: '97', unit: '%'),
        ],
        trend: [
          (day: 'M', bpm: hr - 6),
          (day: 'T', bpm: hr - 3),
          (day: 'W', bpm: hr),
          (day: 'T', bpm: hr - 2),
          (day: 'F', bpm: hr + 2),
          (day: 'S', bpm: hr - 4),
          (day: 'S', bpm: hr),
        ],
        tasks: const [
          (
            title: 'Amlodipine 5 mg',
            description: 'Morning blood pressure tablet',
            time: '8:30 AM',
            status: 'Taken · demo',
            isMedication: true,
          ),
          (
            title: 'Cardiology follow-up',
            description: 'Dr. Ramesh Kumar · City Care Hospital',
            time: '4:30 PM · Today',
            status: 'Upcoming · demo',
            isMedication: false,
          ),
          (
            title: 'Evening walk',
            description: '20 min light walking',
            time: '6:00 PM',
            status: 'Pending · demo',
            isMedication: false,
          ),
        ],
      );
    case 'mother':
      final hr = 72 + (jitter.clamp(-2, 2));
      final sys = 116 + (jitter * 2);
      final dia = 74 + jitter;
      return (
        vitals: [
          (kind: VitalKind.heartRate, label: 'Heart Rate', value: '$hr', unit: 'bpm'),
          (kind: VitalKind.bloodPressure, label: 'Blood Pressure', value: '$sys/$dia', unit: 'mmHg'),
          (kind: VitalKind.temperature, label: 'Temperature', value: '98.1', unit: '°F'),
          (kind: VitalKind.oxygen, label: 'SpO₂', value: '99', unit: '%'),
        ],
        trend: [
          (day: 'M', bpm: hr - 4),
          (day: 'T', bpm: hr - 2),
          (day: 'W', bpm: hr + 1),
          (day: 'T', bpm: hr - 1),
          (day: 'F', bpm: hr + 2),
          (day: 'S', bpm: hr - 3),
          (day: 'S', bpm: hr),
        ],
        tasks: const [
          (
            title: 'Thyroxine 50 mcg',
            description: 'Before breakfast · Sample reminder',
            time: '7:00 AM',
            status: 'Taken · demo',
            isMedication: true,
          ),
          (
            title: 'Calcium + Vitamin D3',
            description: 'After lunch tablet',
            time: '1:30 PM',
            status: 'Pending · demo',
            isMedication: true,
          ),
          (
            title: 'Routine wellness visit',
            description: 'Dr. Meera Iyer · Lotus Clinic',
            time: '11:00 AM · Tomorrow',
            status: 'Upcoming · demo',
            isMedication: false,
          ),
        ],
      );
    case 'self':
      final hr = 68 + (jitter.clamp(-2, 2));
      final sys = 114 + jitter;
      final dia = 72 + jitter;
      return (
        vitals: [
          (kind: VitalKind.heartRate, label: 'Heart Rate', value: '$hr', unit: 'bpm'),
          (kind: VitalKind.bloodPressure, label: 'Blood Pressure', value: '$sys/$dia', unit: 'mmHg'),
          (kind: VitalKind.temperature, label: 'Temperature', value: '98.4', unit: '°F'),
          (kind: VitalKind.oxygen, label: 'SpO₂', value: '99', unit: '%'),
        ],
        trend: [
          (day: 'M', bpm: hr - 4),
          (day: 'T', bpm: hr - 1),
          (day: 'W', bpm: hr + 3),
          (day: 'T', bpm: hr - 1),
          (day: 'F', bpm: hr + 1),
          (day: 'S', bpm: hr - 2),
          (day: 'S', bpm: hr),
        ],
        tasks: const [
          (
            title: 'Vitamin D3 60K',
            description: 'Weekly supplement after lunch',
            time: '1:00 PM',
            status: 'Pending · demo',
            isMedication: true,
          ),
          (
            title: 'Hydration goal',
            description: '8 glasses of water today',
            time: 'All day',
            status: 'In progress · demo',
            isMedication: false,
          ),
        ],
      );
    case 'spouse':
      final hr = 70 + (jitter.clamp(-2, 2));
      final sys = 118 + jitter;
      final dia = 76 + jitter;
      return (
        vitals: [
          (kind: VitalKind.heartRate, label: 'Heart Rate', value: '$hr', unit: 'bpm'),
          (kind: VitalKind.bloodPressure, label: 'Blood Pressure', value: '$sys/$dia', unit: 'mmHg'),
          (kind: VitalKind.temperature, label: 'Temperature', value: '98.0', unit: '°F'),
          (kind: VitalKind.oxygen, label: 'SpO₂', value: '99', unit: '%'),
        ],
        trend: [
          (day: 'M', bpm: hr - 3),
          (day: 'T', bpm: hr - 1),
          (day: 'W', bpm: hr + 2),
          (day: 'T', bpm: hr),
          (day: 'F', bpm: hr + 1),
          (day: 'S', bpm: hr - 3),
          (day: 'S', bpm: hr),
        ],
        tasks: const [
          (
            title: 'Multivitamin tablet',
            description: 'After breakfast · Sample reminder',
            time: '9:00 AM',
            status: 'Taken · demo',
            isMedication: true,
          ),
          (
            title: 'Dental checkup',
            description: 'Dr. Kavitha Rao · Smile Care',
            time: '5:00 PM · Friday',
            status: 'Upcoming · demo',
            isMedication: false,
          ),
        ],
      );
    case 'child':
      final hr = 86 + (jitter.clamp(-2, 2));
      final sys = 104 + jitter;
      final dia = 66 + jitter;
      return (
        vitals: [
          (kind: VitalKind.heartRate, label: 'Heart Rate', value: '$hr', unit: 'bpm'),
          (kind: VitalKind.bloodPressure, label: 'Blood Pressure', value: '$sys/$dia', unit: 'mmHg'),
          (kind: VitalKind.temperature, label: 'Temperature', value: '98.6', unit: '°F'),
          (kind: VitalKind.oxygen, label: 'SpO₂', value: '99', unit: '%'),
        ],
        trend: [
          (day: 'M', bpm: hr - 4),
          (day: 'T', bpm: hr - 1),
          (day: 'W', bpm: hr + 3),
          (day: 'T', bpm: hr - 2),
          (day: 'F', bpm: hr + 2),
          (day: 'S', bpm: hr - 3),
          (day: 'S', bpm: hr),
        ],
        tasks: const [
          (
            title: 'Chewable multivitamin',
            description: 'Morning gummy · Sample reminder',
            time: '8:00 AM',
            status: 'Taken · demo',
            isMedication: true,
          ),
          (
            title: 'Pediatric checkup',
            description: 'Dr. Arjun Menon · Kids Care',
            time: '3:30 PM · Saturday',
            status: 'Upcoming · demo',
            isMedication: false,
          ),
        ],
      );
    default:
      final hr = 74 + _seedOffset(profileKey, span: 11) - 4;
      final sys = 118 + (_seedOffset(profileKey, span: 9) * 2) - 6;
      final dia = 76 + _seedOffset(profileKey, span: 7) - 3;
      final spo2 = 97 + _seedOffset(profileKey, span: 3);
      return (
        vitals: [
          (kind: VitalKind.heartRate, label: 'Heart Rate', value: '$hr', unit: 'bpm'),
          (kind: VitalKind.bloodPressure, label: 'Blood Pressure', value: '$sys/$dia', unit: 'mmHg'),
          (kind: VitalKind.temperature, label: 'Temperature', value: '98.2', unit: '°F'),
          (kind: VitalKind.oxygen, label: 'SpO₂', value: '$spo2', unit: '%'),
        ],
        trend: [
          (day: 'M', bpm: hr - 5),
          (day: 'T', bpm: hr - 2),
          (day: 'W', bpm: hr + 1),
          (day: 'T', bpm: hr),
          (day: 'F', bpm: hr + 3),
          (day: 'S', bpm: hr - 4),
          (day: 'S', bpm: hr),
        ],
        tasks: const [
          (
            title: 'Daily wellness tablet',
            description: 'Sample medication reminder',
            time: '9:30 AM',
            status: 'Pending · demo',
            isMedication: true,
          ),
          (
            title: 'Routine checkup',
            description: 'Dr. Anand Raj · Family Clinic',
            time: '5:15 PM · Upcoming',
            status: 'Upcoming · demo',
            isMedication: false,
          ),
        ],
      );
  }
}

class DashboardMockRepository implements DashboardRepository {
  final String userName;
  final String familyProfile;
  final String? profileKey;
  final String? profileName;
  final String? relationship;

  const DashboardMockRepository({
    this.userName = 'Arjun',
    this.familyProfile = 'Father’s profile',
    this.profileKey,
    this.profileName,
    this.relationship,
  });

  /// Returns distinct sample dashboard data for the given family profile.
  DashboardData buildForProfile({
    required String? profileKey,
    required String? profileName,
    required String? relationship,
    String? overrideFamilyProfile,
  }) {
    final trimmed = userName.trim();
    final parts = trimmed.split(RegExp(r'\s+'));
    final initials = parts.length > 1
        ? parts.take(2).map((part) => part[0]).join().toUpperCase()
        : trimmed.isEmpty
        ? 'EC'
        : trimmed.substring(0, trimmed.length < 2 ? 1 : 2).toUpperCase();

    final sample = _sampleDashboardFor(
      profileKey: profileKey,
      relationship: relationship,
    );

    return DashboardData(
      userName: userName,
      initials: initials,
      familyProfile:
          overrideFamilyProfile ?? _profileTitle(profileName, relationship),
      vitals: sample.vitals,
      heartRateTrend: sample.trend,
      careTasks: sample.tasks,
    );
  }

  @override
  Future<DashboardData> fetchDashboard() async {
    if (relationship != null || profileKey != null) {
      return buildForProfile(
        profileKey: profileKey,
        profileName: profileName,
        relationship: relationship,
        overrideFamilyProfile: profileName == null ? familyProfile : null,
      );
    }

    return DashboardData(
      userName: userName,
      initials: userName.trim().split(RegExp(r'\s+')).length > 1
          ? userName
                .trim()
                .split(RegExp(r'\s+'))
                .take(2)
                .map((part) => part[0])
                .join()
                .toUpperCase()
          : userName.trim().isEmpty
          ? 'EC'
          : userName
                .trim()
                .substring(0, userName.trim().length < 2 ? 1 : 2)
                .toUpperCase(),
      familyProfile: familyProfile,
      vitals: [
        (
          kind: VitalKind.heartRate,
          label: 'Heart Rate',
          value: '78',
          unit: 'bpm',
        ),
        (
          kind: VitalKind.bloodPressure,
          label: 'Blood Pressure',
          value: '120/80',
          unit: 'mmHg',
        ),
        (
          kind: VitalKind.temperature,
          label: 'Temperature',
          value: '96.8',
          unit: '°F',
        ),
        (kind: VitalKind.oxygen, label: 'SpO₂', value: '98', unit: '%'),
      ],
      heartRateTrend: [
        (day: 'M', bpm: 68),
        (day: 'T', bpm: 74),
        (day: 'W', bpm: 78),
        (day: 'T', bpm: 74),
        (day: 'F', bpm: 78),
        (day: 'S', bpm: 66),
        (day: 'S', bpm: 78),
      ],
      careTasks: [
        (
          title: 'Morning medication',
          description: 'Sample medication reminder',
          time: '9:00 AM',
          status: 'Taken · demo',
          isMedication: true,
        ),
        (
          title: 'Doctor appointment',
          description: 'General physician',
          time: '4:30 PM · Today',
          status: 'Upcoming · demo',
          isMedication: false,
        ),
      ],
    );
  }
}

import 'package:flutter/material.dart';

import '../../domain/entities/care_models.dart';

/// In-memory per-member care state for the Care tab preview/demo workflow.
/// Keeps separate medicines, tasks, appointments, emergency contacts,
/// location settings, and history for each family member.
class CareMockStore {
  final Map<String, MemberCareData> _data = {};
  int _counter = 100;

  String _nextId(String prefix) => '$prefix-${++_counter}';

  MemberCareData forMember(CareMember member) {
    return _data.putIfAbsent(member.id, () => _seedFor(member));
  }

  int _seedOffset(String id, {int span = 5}) {
    var hash = 0;
    for (final code in id.codeUnits) {
      hash = ((hash * 31) + code) & 0x7fffffff;
    }
    return hash % span;
  }

  String _normalizedRel(String relationship) {
    final lower = relationship.trim().toLowerCase();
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
    return 'other';
  }

  MemberCareData _seedFor(CareMember member) {
    final now = DateTime.now();
    final rel = _normalizedRel(member.relationship);
    final jitter = _seedOffset(member.id) - 2; // -2..+2

    switch (rel) {
      case 'father':
        final hr = 78 + jitter.clamp(-1, 2);
        final sys = 128 + (jitter * 2);
        final dia = 84 + jitter;
        return MemberCareData(
          medicines: const [
            MedicineReminder(
              id: 'med-f1',
              name: 'Amlodipine',
              dosage: '5 mg · Morning',
              time: '8:30 AM',
              status: MedicineStatus.taken,
            ),
            MedicineReminder(
              id: 'med-f2',
              name: 'Metformin',
              dosage: '500 mg · After breakfast',
              time: '9:15 AM',
              status: MedicineStatus.pending,
            ),
            MedicineReminder(
              id: 'med-f3',
              name: 'Atorvastatin',
              dosage: '10 mg · After dinner',
              time: '8:30 PM',
              status: MedicineStatus.pending,
            ),
          ],
          appointments: [
            DoctorAppointment(
              id: 'apt-f1',
              doctorName: 'Dr. Ramesh Kumar',
              hospital: 'City Care Hospital',
              dateTime: now.add(const Duration(hours: 3)),
              reminderEnabled: true,
              reminderLead: '1 hour before',
            ),
          ],
          tasks: const [
            DailyCareTask(
              id: 'task-f1',
              title: 'Blood pressure check',
              category: 'exercise',
              target: 'Morning & evening log',
              completed: true,
            ),
            DailyCareTask(
              id: 'task-f2',
              title: 'Evening walk',
              category: 'walk',
              target: '20 min light walk',
            ),
            DailyCareTask(
              id: 'task-f3',
              title: 'Low-sodium meals',
              category: 'meals',
              target: 'Balanced home diet',
            ),
            DailyCareTask(
              id: 'task-f4',
              title: 'Drink water',
              category: 'water',
              target: '7 glasses today',
            ),
          ],
          metrics: [
            HealthMonitorMetric(
              label: 'Heart rate',
              value: '$hr',
              unit: 'bpm',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 18)),
              icon: Icons.monitor_heart_outlined,
            ),
            HealthMonitorMetric(
              label: 'Blood pressure',
              value: '$sys/$dia',
              unit: 'mmHg',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 1)),
              icon: Icons.bloodtype_outlined,
            ),
            HealthMonitorMetric(
              label: 'SpO₂',
              value: '97',
              unit: '%',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 18)),
              icon: Icons.air_rounded,
            ),
            HealthMonitorMetric(
              label: 'Temperature',
              value: '97.2',
              unit: '°F',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 2)),
              icon: Icons.thermostat_outlined,
            ),
          ],
          emergencyContacts: const [
            EmergencyContact(
              id: 'emg-f1',
              name: 'Karthik Sharma',
              relation: 'Son · Caregiver',
              phone: '+91 90000 00001',
            ),
            EmergencyContact(
              id: 'emg-f2',
              name: 'Dr. Ramesh Kumar Clinic',
              relation: 'Cardiologist',
              phone: '+91 90000 00012',
            ),
          ],
          history: [
            CareHistoryEntry(
              id: 'his-f1',
              type: CareHistoryType.medicine,
              title: 'Amlodipine (5 mg)',
              detail: 'Marked as Taken at 8:30 AM · Sample history',
              timestamp: now.subtract(const Duration(hours: 2)),
              badge: 'Taken',
            ),
            CareHistoryEntry(
              id: 'his-f2',
              type: CareHistoryType.task,
              title: 'Morning BP check',
              detail: '$sys/$dia mmHg logged · Sample history',
              timestamp: now.subtract(const Duration(hours: 4)),
              badge: 'Completed',
            ),
            CareHistoryEntry(
              id: 'his-f3',
              type: CareHistoryType.appointment,
              title: 'Dr. Ramesh Kumar · Lipid review',
              detail: 'City Care Hospital · Previous visit',
              timestamp: now.subtract(const Duration(days: 14)),
              badge: 'Visited',
            ),
          ],
        );

      case 'mother':
        final hr = 72 + jitter.clamp(-2, 2);
        final sys = 116 + (jitter * 2);
        final dia = 74 + jitter;
        return MemberCareData(
          medicines: const [
            MedicineReminder(
              id: 'med-m1',
              name: 'Thyroxine',
              dosage: '50 mcg · Empty stomach',
              time: '7:00 AM',
              status: MedicineStatus.taken,
            ),
            MedicineReminder(
              id: 'med-m2',
              name: 'Calcium + Vitamin D3',
              dosage: '1 tablet · After lunch',
              time: '1:30 PM',
              status: MedicineStatus.pending,
            ),
            MedicineReminder(
              id: 'med-m3',
              name: 'Iron supplement',
              dosage: '1 capsule · Evening',
              time: '7:00 PM',
              status: MedicineStatus.pending,
            ),
          ],
          appointments: [
            DoctorAppointment(
              id: 'apt-m1',
              doctorName: 'Dr. Meera Iyer',
              hospital: 'Lotus Women & Wellness Clinic',
              dateTime: now.add(const Duration(days: 1, hours: 2)),
              reminderEnabled: true,
              reminderLead: '1 hour before',
            ),
          ],
          tasks: const [
            DailyCareTask(
              id: 'task-m1',
              title: 'Drink water',
              category: 'water',
              target: '8 glasses today',
              completed: true,
            ),
            DailyCareTask(
              id: 'task-m2',
              title: 'Gentle yoga & stretching',
              category: 'exercise',
              target: '15 min morning session',
              completed: true,
            ),
            DailyCareTask(
              id: 'task-m3',
              title: 'Calcium-rich lunch',
              category: 'meals',
              target: 'Balanced home meal',
            ),
            DailyCareTask(
              id: 'task-m4',
              title: 'Sleep routine',
              category: 'sleep',
              target: '8 hours rest',
            ),
          ],
          metrics: [
            HealthMonitorMetric(
              label: 'Heart rate',
              value: '$hr',
              unit: 'bpm',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 32)),
              icon: Icons.monitor_heart_outlined,
            ),
            HealthMonitorMetric(
              label: 'Blood pressure',
              value: '$sys/$dia',
              unit: 'mmHg',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 2)),
              icon: Icons.bloodtype_outlined,
            ),
            HealthMonitorMetric(
              label: 'SpO₂',
              value: '99',
              unit: '%',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 32)),
              icon: Icons.air_rounded,
            ),
            HealthMonitorMetric(
              label: 'Temperature',
              value: '98.1',
              unit: '°F',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 3)),
              icon: Icons.thermostat_outlined,
            ),
          ],
          emergencyContacts: const [
            EmergencyContact(
              id: 'emg-m1',
              name: 'Ananya Sharma',
              relation: 'Daughter · Caregiver',
              phone: '+91 90000 00001',
            ),
            EmergencyContact(
              id: 'emg-m2',
              name: 'Dr. Meera Iyer Clinic',
              relation: 'Physician',
              phone: '+91 90000 00024',
            ),
          ],
          history: [
            CareHistoryEntry(
              id: 'his-m1',
              type: CareHistoryType.medicine,
              title: 'Thyroxine (50 mcg)',
              detail: 'Marked as Taken at 7:00 AM · Sample history',
              timestamp: now.subtract(const Duration(hours: 5)),
              badge: 'Taken',
            ),
            CareHistoryEntry(
              id: 'his-m2',
              type: CareHistoryType.task,
              title: 'Gentle yoga & stretching',
              detail: '15 min session completed · Sample history',
              timestamp: now.subtract(const Duration(hours: 3)),
              badge: 'Completed',
            ),
            CareHistoryEntry(
              id: 'his-m3',
              type: CareHistoryType.appointment,
              title: 'Dr. Meera Iyer · Thyroid panel check',
              detail: 'Lotus Clinic · Previous visit',
              timestamp: now.subtract(const Duration(days: 20)),
              badge: 'Visited',
            ),
          ],
        );

      case 'self':
        final hr = 68 + jitter.clamp(-2, 2);
        final sys = 114 + jitter;
        final dia = 72 + jitter;
        return MemberCareData(
          medicines: const [
            MedicineReminder(
              id: 'med-s1',
              name: 'Vitamin D3 60K',
              dosage: '1 softgel · Weekly after lunch',
              time: '1:00 PM',
              status: MedicineStatus.pending,
            ),
            MedicineReminder(
              id: 'med-s2',
              name: 'Omega-3 Fish Oil',
              dosage: '1 capsule · After dinner',
              time: '8:00 PM',
              status: MedicineStatus.pending,
            ),
          ],
          appointments: [
            DoctorAppointment(
              id: 'apt-s1',
              doctorName: 'Dr. Priya Nair',
              hospital: 'Apollo Wellness Clinic',
              dateTime: now.add(const Duration(days: 5, hours: 1)),
              reminderEnabled: true,
              reminderLead: '1 hour before',
            ),
          ],
          tasks: const [
            DailyCareTask(
              id: 'task-s1',
              title: 'Drink water',
              category: 'water',
              target: '8 glasses today',
              completed: true,
            ),
            DailyCareTask(
              id: 'task-s2',
              title: 'Morning jog / brisk walk',
              category: 'walk',
              target: '30 min cardio',
            ),
            DailyCareTask(
              id: 'task-s3',
              title: 'Screen break before bed',
              category: 'sleep',
              target: '30 min wind-down',
            ),
          ],
          metrics: [
            HealthMonitorMetric(
              label: 'Heart rate',
              value: '$hr',
              unit: 'bpm',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 40)),
              icon: Icons.monitor_heart_outlined,
            ),
            HealthMonitorMetric(
              label: 'Blood pressure',
              value: '$sys/$dia',
              unit: 'mmHg',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 3)),
              icon: Icons.bloodtype_outlined,
            ),
            HealthMonitorMetric(
              label: 'SpO₂',
              value: '99',
              unit: '%',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 40)),
              icon: Icons.air_rounded,
            ),
            HealthMonitorMetric(
              label: 'Temperature',
              value: '98.4',
              unit: '°F',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 4)),
              icon: Icons.thermostat_outlined,
            ),
          ],
          emergencyContacts: const [
            EmergencyContact(
              id: 'emg-s1',
              name: 'Suresh Patel',
              relation: 'Family Contact',
              phone: '+91 90000 00002',
            ),
          ],
          history: [
            CareHistoryEntry(
              id: 'his-s1',
              type: CareHistoryType.task,
              title: 'Morning hydration check',
              detail: 'Logged 4 glasses before noon · Sample history',
              timestamp: now.subtract(const Duration(hours: 2)),
              badge: 'Completed',
            ),
            CareHistoryEntry(
              id: 'his-s2',
              type: CareHistoryType.appointment,
              title: 'Dr. Priya Nair · Annual health check',
              detail: 'Apollo Wellness Clinic · Previous visit',
              timestamp: now.subtract(const Duration(days: 30)),
              badge: 'Visited',
            ),
          ],
        );

      case 'spouse':
        final hr = 70 + jitter.clamp(-2, 2);
        final sys = 118 + jitter;
        final dia = 76 + jitter;
        return MemberCareData(
          medicines: const [
            MedicineReminder(
              id: 'med-sp1',
              name: 'Multivitamin',
              dosage: '1 tablet · After breakfast',
              time: '9:00 AM',
              status: MedicineStatus.taken,
            ),
          ],
          appointments: [
            DoctorAppointment(
              id: 'apt-sp1',
              doctorName: 'Dr. Kavitha Rao',
              hospital: 'Smile Care Dental',
              dateTime: now.add(const Duration(days: 4, hours: 4)),
              reminderEnabled: true,
              reminderLead: '2 hours before',
            ),
          ],
          tasks: const [
            DailyCareTask(
              id: 'task-sp1',
              title: 'Morning stretch',
              category: 'exercise',
              target: '10 min mobility',
              completed: true,
            ),
            DailyCareTask(
              id: 'task-sp2',
              title: 'Drink water',
              category: 'water',
              target: '8 glasses today',
            ),
          ],
          metrics: [
            HealthMonitorMetric(
              label: 'Heart rate',
              value: '$hr',
              unit: 'bpm',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 20)),
              icon: Icons.monitor_heart_outlined,
            ),
            HealthMonitorMetric(
              label: 'Blood pressure',
              value: '$sys/$dia',
              unit: 'mmHg',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 2)),
              icon: Icons.bloodtype_outlined,
            ),
            HealthMonitorMetric(
              label: 'SpO₂',
              value: '99',
              unit: '%',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 20)),
              icon: Icons.air_rounded,
            ),
            HealthMonitorMetric(
              label: 'Temperature',
              value: '98.0',
              unit: '°F',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 3)),
              icon: Icons.thermostat_outlined,
            ),
          ],
          emergencyContacts: const [
            EmergencyContact(
              id: 'emg-sp1',
              name: 'Vikram Nair',
              relation: 'Family Contact',
              phone: '+91 90000 00001',
            ),
          ],
          history: [
            CareHistoryEntry(
              id: 'his-sp1',
              type: CareHistoryType.medicine,
              title: 'Multivitamin',
              detail: 'Marked as Taken at 9:00 AM · Sample history',
              timestamp: now.subtract(const Duration(hours: 3)),
              badge: 'Taken',
            ),
          ],
        );

      case 'child':
        final hr = 86 + jitter.clamp(-2, 2);
        final sys = 104 + jitter;
        final dia = 66 + jitter;
        return MemberCareData(
          medicines: const [
            MedicineReminder(
              id: 'med-c1',
              name: 'Chewable multivitamin',
              dosage: '1 gummy · Morning',
              time: '8:00 AM',
              status: MedicineStatus.taken,
            ),
          ],
          appointments: [
            DoctorAppointment(
              id: 'apt-c1',
              doctorName: 'Dr. Arjun Menon',
              hospital: 'Kids Care Clinic',
              dateTime: now.add(const Duration(days: 6, hours: 2)),
              reminderEnabled: true,
              reminderLead: '1 hour before',
            ),
          ],
          tasks: const [
            DailyCareTask(
              id: 'task-c1',
              title: 'Outdoor play',
              category: 'walk',
              target: '45 min activity',
              completed: true,
            ),
            DailyCareTask(
              id: 'task-c2',
              title: 'Early bedtime',
              category: 'sleep',
              target: '9–10 hours sleep',
            ),
          ],
          metrics: [
            HealthMonitorMetric(
              label: 'Heart rate',
              value: '$hr',
              unit: 'bpm',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 15)),
              icon: Icons.monitor_heart_outlined,
            ),
            HealthMonitorMetric(
              label: 'Blood pressure',
              value: '$sys/$dia',
              unit: 'mmHg',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 3)),
              icon: Icons.bloodtype_outlined,
            ),
            HealthMonitorMetric(
              label: 'SpO₂',
              value: '99',
              unit: '%',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 15)),
              icon: Icons.air_rounded,
            ),
            HealthMonitorMetric(
              label: 'Temperature',
              value: '98.6',
              unit: '°F',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 2)),
              icon: Icons.thermostat_outlined,
            ),
          ],
          emergencyContacts: const [
            EmergencyContact(
              id: 'emg-c1',
              name: 'Deepa Menon',
              relation: 'Parent',
              phone: '+91 90000 00001',
            ),
          ],
          history: [
            CareHistoryEntry(
              id: 'his-c1',
              type: CareHistoryType.medicine,
              title: 'Chewable multivitamin',
              detail: 'Marked as Taken at 8:00 AM · Sample history',
              timestamp: now.subtract(const Duration(hours: 4)),
              badge: 'Taken',
            ),
          ],
        );

      default:
        final hr = 74 + _seedOffset(member.id, span: 11) - 4;
        final sys = 118 + (_seedOffset(member.id, span: 9) * 2) - 6;
        final dia = 76 + _seedOffset(member.id, span: 7) - 3;
        final spo2 = 97 + _seedOffset(member.id, span: 3);
        return MemberCareData(
          medicines: const [
            MedicineReminder(
              id: 'med-o1',
              name: 'Daily wellness tablet',
              dosage: '1 tablet · After breakfast',
              time: '9:30 AM',
              status: MedicineStatus.pending,
            ),
          ],
          appointments: [
            DoctorAppointment(
              id: 'apt-o1',
              doctorName: 'Dr. Anand Raj',
              hospital: 'Family Health Clinic',
              dateTime: now.add(const Duration(days: 3, hours: 3)),
              reminderEnabled: true,
              reminderLead: '1 hour before',
            ),
          ],
          tasks: const [
            DailyCareTask(
              id: 'task-o1',
              title: 'Drink water',
              category: 'water',
              target: '8 glasses today',
              completed: true,
            ),
            DailyCareTask(
              id: 'task-o2',
              title: 'Light walk',
              category: 'walk',
              target: '20 min walk',
            ),
          ],
          metrics: [
            HealthMonitorMetric(
              label: 'Heart rate',
              value: '$hr',
              unit: 'bpm',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 25)),
              icon: Icons.monitor_heart_outlined,
            ),
            HealthMonitorMetric(
              label: 'Blood pressure',
              value: '$sys/$dia',
              unit: 'mmHg',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 2)),
              icon: Icons.bloodtype_outlined,
            ),
            HealthMonitorMetric(
              label: 'SpO₂',
              value: '$spo2',
              unit: '%',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(minutes: 25)),
              icon: Icons.air_rounded,
            ),
            HealthMonitorMetric(
              label: 'Temperature',
              value: '98.2',
              unit: '°F',
              status: 'Sample',
              recordedAt: now.subtract(const Duration(hours: 3)),
              icon: Icons.thermostat_outlined,
            ),
          ],
          emergencyContacts: const [
            EmergencyContact(
              id: 'emg-o1',
              name: 'Karthik Sharma',
              relation: 'Family',
              phone: '+91 90000 00001',
            ),
          ],
          history: [
            CareHistoryEntry(
              id: 'his-o1',
              type: CareHistoryType.task,
              title: 'Daily check-in',
              detail: 'Sample history entry for ${member.name}',
              timestamp: now.subtract(const Duration(hours: 3)),
              badge: 'Completed',
            ),
          ],
        );
    }
  }

  void addMedicine(
    CareMember member, {
    required String name,
    required String dosage,
    required String time,
  }) {
    final current = forMember(member);
    final reminder = MedicineReminder(
      id: _nextId('med'),
      name: name.trim(),
      dosage: dosage.trim(),
      time: time.trim(),
    );
    _data[member.id] = current.copyWith(
      medicines: [reminder, ...current.medicines],
    );
  }

  void setMedicineStatus(
    CareMember member,
    String medicineId,
    MedicineStatus status,
  ) {
    final current = forMember(member);
    MedicineReminder? updated;
    final meds = current.medicines.map((m) {
      if (m.id == medicineId) {
        updated = m.copyWith(status: status);
        return updated!;
      }
      return m;
    }).toList();

    final history = [...current.history];
    if (updated != null && status != MedicineStatus.pending) {
      final label = status == MedicineStatus.taken ? 'Taken' : 'Skipped';
      history.insert(
        0,
        CareHistoryEntry(
          id: _nextId('his'),
          type: CareHistoryType.medicine,
          title: '${updated!.name} (${updated!.dosage})',
          detail: 'Marked as $label at ${updated!.time}',
          timestamp: DateTime.now(),
          badge: label,
        ),
      );
    }

    _data[member.id] = current.copyWith(medicines: meds, history: history);
  }

  void addAppointment(
    CareMember member, {
    required String doctorName,
    required String hospital,
    required DateTime dateTime,
    required bool reminderEnabled,
  }) {
    final current = forMember(member);
    final appointment = DoctorAppointment(
      id: _nextId('apt'),
      doctorName: doctorName.trim(),
      hospital: hospital.trim(),
      dateTime: dateTime,
      reminderEnabled: reminderEnabled,
    );
    _data[member.id] = current.copyWith(
      appointments: [appointment, ...current.appointments],
      history: [
        CareHistoryEntry(
          id: _nextId('his'),
          type: CareHistoryType.appointment,
          title: '${appointment.doctorName} · ${appointment.hospital}',
          detail: reminderEnabled
              ? 'Scheduled with 1 hour prior reminder'
              : 'Scheduled without reminder',
          timestamp: DateTime.now(),
          badge: 'Scheduled',
        ),
        ...current.history,
      ],
    );
  }

  void toggleAppointmentReminder(CareMember member, String appointmentId) {
    final current = forMember(member);
    final appointments = current.appointments
        .map(
          (a) => a.id == appointmentId
              ? a.copyWith(reminderEnabled: !a.reminderEnabled)
              : a,
        )
        .toList();
    _data[member.id] = current.copyWith(appointments: appointments);
  }

  void addTask(
    CareMember member, {
    required String title,
    required String category,
    required String target,
  }) {
    final current = forMember(member);
    final task = DailyCareTask(
      id: _nextId('task'),
      title: title.trim(),
      category: category,
      target: target.trim(),
    );
    _data[member.id] = current.copyWith(tasks: [...current.tasks, task]);
  }

  void toggleTask(CareMember member, String taskId) {
    final current = forMember(member);
    DailyCareTask? updated;
    final tasks = current.tasks.map((t) {
      if (t.id == taskId) {
        updated = t.copyWith(completed: !t.completed);
        return updated!;
      }
      return t;
    }).toList();

    final history = [...current.history];
    if (updated != null && updated!.completed) {
      history.insert(
        0,
        CareHistoryEntry(
          id: _nextId('his'),
          type: CareHistoryType.task,
          title: updated!.title,
          detail: '${updated!.target} · Completed',
          timestamp: DateTime.now(),
          badge: 'Completed',
        ),
      );
    }
    _data[member.id] = current.copyWith(tasks: tasks, history: history);
  }

  void addEmergencyContact(
    CareMember member, {
    required String name,
    required String relation,
    required String phone,
  }) {
    final current = forMember(member);
    _data[member.id] = current.copyWith(
      emergencyContacts: [
        ...current.emergencyContacts,
        EmergencyContact(
          id: _nextId('emg'),
          name: name.trim(),
          relation: relation.trim(),
          phone: phone.trim(),
        ),
      ],
    );
  }

  void removeEmergencyContact(CareMember member, String contactId) {
    final current = forMember(member);
    _data[member.id] = current.copyWith(
      emergencyContacts: current.emergencyContacts
          .where((c) => c.id != contactId)
          .toList(),
    );
  }

  void setLocationConsent(CareMember member, bool enabled) {
    final current = forMember(member);
    _data[member.id] = current.copyWith(locationConsent: enabled);
  }

  void setSafeRadius(CareMember member, double meters) {
    final current = forMember(member);
    _data[member.id] = current.copyWith(safeRadiusMeters: meters);
  }

  void logSosPreview(CareMember member) {
    final current = forMember(member);
    _data[member.id] = current.copyWith(
      history: [
        CareHistoryEntry(
          id: _nextId('his'),
          type: CareHistoryType.sos,
          title: 'SOS alert preview triggered',
          detail:
              '${current.emergencyContacts.length} contact(s) configured (demo preview — no SMS sent)',
          timestamp: DateTime.now(),
          badge: 'SOS Preview',
        ),
        ...current.history,
      ],
    );
  }
}

import 'package:flutter/material.dart';

import '../../../../app/theme/dashboard_colors.dart';
import '../../../../shared/widgets/app_bottom_navigation.dart';
import '../../../../shared/widgets/profile_switcher_dropdown.dart';
import '../../../onboarding/domain/family_setup.dart';
import '../../../records/data/repositories/lab_report_api_repository.dart';
import '../../../records/presentation/screens/report_assistant_screen.dart';
import '../../data/repositories/care_api_repository.dart';
import '../../data/repositories/care_mock_store.dart';
import '../../domain/entities/care_models.dart';

class CareScreen extends StatefulWidget {
  final LabReportApiRepository? labReportsRepository;
  final FamilySetupStore? demoSetup;
  final String? demoUserName;

  const CareScreen({
    super.key,
    this.labReportsRepository,
    this.demoSetup,
    this.demoUserName,
  });

  @override
  State<CareScreen> createState() => _CareScreenState();
}

enum _CareTab { daily, monitor, history }

class _CareScreenState extends State<CareScreen> {
  final _store = CareMockStore();
  late final CareApiRepository? _careApi = widget.labReportsRepository == null
      ? null
      : CareApiRepository(widget.labReportsRepository!.auth);
  final Map<String, MemberCareData> _liveCareCache = {};

  List<CareMember> _members = const [];
  int _selectedMemberIndex = 0;
  _CareTab _activeTab = _CareTab.daily;
  CareHistoryType? _historyFilter;
  bool _loadingMembers = false;
  bool _loadingCare = false;
  bool _savingCare = false;
  String? _careError;
  bool _openingAssistant = false;
  int _careLoadGeneration = 0;

  @override
  void initState() {
    super.initState();
    widget.labReportsRepository?.activePatientId.addListener(
      _onActivePatientChanged,
    );
    widget.labReportsRepository?.profilesRevision.addListener(
      _onProfilesRevisionChanged,
    );
    widget.demoSetup?.selectedProfileIndex.addListener(
      _onDemoSelectionChanged,
    );
    _initMembers();
  }

  @override
  void dispose() {
    widget.labReportsRepository?.activePatientId.removeListener(
      _onActivePatientChanged,
    );
    widget.labReportsRepository?.profilesRevision.removeListener(
      _onProfilesRevisionChanged,
    );
    widget.demoSetup?.selectedProfileIndex.removeListener(
      _onDemoSelectionChanged,
    );
    super.dispose();
  }

  void _onActivePatientChanged() {
    if (!mounted) return;
    final activeId = widget.labReportsRepository?.activePatientId.value;
    if (activeId == null) return;
    final idx = _members.indexWhere((m) => m.id == activeId);
    if (idx >= 0 && idx != _selectedMemberIndex) {
      setState(() {
        _selectedMemberIndex = idx;
        _historyFilter = null;
      });
      _loadCareFor(_members[idx]);
    }
  }

  Future<void> _loadCareFor(CareMember member) async {
    final api = _careApi;
    if (api == null || member.id.startsWith('demo-') || member.id == 'default') {
      return;
    }
    final generation = ++_careLoadGeneration;
    setState(() {
      _loadingCare = true;
      _careError = null;
    });
    try {
      final fetched = await api.fetchOverview(member.id);
      if (!mounted || generation != _careLoadGeneration) return;
      final sampleMetrics = _store.forMember(member).metrics;
      setState(() {
        _liveCareCache[member.id] = fetched.copyWith(metrics: sampleMetrics);
      });
    } catch (error) {
      if (!mounted || generation != _careLoadGeneration) return;
      setState(() => _careError = error.toString());
    } finally {
      if (mounted && generation == _careLoadGeneration) {
        setState(() => _loadingCare = false);
      }
    }
  }

  Future<void> _mutateCare(
    CareMember member,
    Future<void> Function(CareApiRepository api) action, {
    String? successMessage,
  }) async {
    final api = _careApi;
    if (api == null || member.id.startsWith('demo-') || member.id == 'default') {
      return;
    }
    setState(() => _savingCare = true);
    try {
      await action(api);
      await _loadCareFor(member);
      if (mounted && successMessage != null) _showSnack(successMessage);
    } catch (error) {
      if (mounted) _showSnack(error.toString());
    } finally {
      if (mounted) setState(() => _savingCare = false);
    }
  }

  MemberCareData _dataFor(CareMember member) {
    final api = _careApi;
    if (api != null &&
        !member.id.startsWith('demo-') &&
        member.id != 'default') {
      return _liveCareCache[member.id] ??
          MemberCareData(metrics: _store.forMember(member).metrics);
    }
    return _store.forMember(member);
  }

  void _onProfilesRevisionChanged() {
    if (!mounted) return;
    _initMembers(forceRefresh: true);
  }

  void _onDemoSelectionChanged() {
    if (!mounted || widget.labReportsRepository != null) return;
    final demoSetup = widget.demoSetup;
    if (demoSetup == null || _members.isEmpty) return;
    final idx = demoSetup.selectedProfileIndex.value.clamp(
      0,
      _members.length - 1,
    );
    if (idx != _selectedMemberIndex) {
      setState(() {
        _selectedMemberIndex = idx;
        _historyFilter = null;
      });
    }
  }

  Future<void> _initMembers({bool forceRefresh = false}) async {
    final labRepo = widget.labReportsRepository;
    if (labRepo != null) {
      setState(() => _loadingMembers = true);
      try {
        final patients = await labRepo.fetchPatients(
          forceRefresh: forceRefresh,
        );
        if (!mounted) return;
        if (patients.isNotEmpty) {
          final selected = labRepo.selectedPatient(patients);
          final selectedIdx = selected == null
              ? 0
              : patients.indexWhere((p) => p.id == selected.id);
          setState(() {
            _members = [
              for (final p in patients)
                CareMember(
                  id: p.id,
                  name: p.name,
                  relationship: p.relationship,
                ),
            ];
            _selectedMemberIndex = selectedIdx >= 0 ? selectedIdx : 0;
            _loadingMembers = false;
          });
          await _loadCareFor(_members[_selectedMemberIndex]);
          return;
        }
      } catch (error) {
        if (!mounted) return;
        setState(() {
          _loadingMembers = false;
          _careError = labErrorMessage(error);
        });
        return;
      }
    }

    if (!mounted) return;
    final demoSetup = widget.demoSetup;
    final fallbackName =
        widget.demoUserName ?? demoSetup?.userName ?? 'Care User';
    final members = demoSetup != null
        ? [
            for (final p in demoSetup.effectiveDemoProfiles)
              CareMember(id: p.id, name: p.name, relationship: p.relationship),
          ]
        : [
            const CareMember(
              id: 'demo-father',
              name: 'Father',
              relationship: 'father',
            ),
            const CareMember(
              id: 'demo-mother',
              name: 'Mother',
              relationship: 'mother',
            ),
            CareMember(
              id: 'demo-self',
              name: fallbackName,
              relationship: 'self',
            ),
          ];
    final demoIdx = demoSetup == null
        ? 0
        : demoSetup.selectedProfileIndex.value.clamp(0, members.length - 1);
    setState(() {
      _loadingMembers = false;
      _members = members;
      _selectedMemberIndex = demoIdx;
    });
  }

  CareMember get _selectedMember {
    if (_members.isEmpty) {
      return const CareMember(
        id: 'default',
        name: 'Family Member',
        relationship: 'self',
      );
    }
    final idx = _selectedMemberIndex.clamp(0, _members.length - 1);
    return _members[idx];
  }

  void _showSnack(String message) {
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _openReportAssistant() async {
    final labRepo = widget.labReportsRepository;
    if (labRepo == null) {
      _showSnack('Sign in with the live backend to use AI Report Assistant.');
      return;
    }
    if (_openingAssistant) return;
    setState(() => _openingAssistant = true);
    try {
      final patients = await labRepo.fetchPatients();
      if (!mounted) return;
      if (patients.isEmpty) {
        _showSnack('Add a family member and upload a lab report first.');
        return;
      }
      await Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) => ReportAssistantScreen(
            repository: labRepo,
            initialPatient: labRepo.selectedPatient(patients)!,
            patients: patients,
          ),
        ),
      );
    } catch (error) {
      if (mounted) _showSnack(labErrorMessage(error));
    } finally {
      if (mounted) setState(() => _openingAssistant = false);
    }
  }

  String _formatDateTime(DateTime dt) {
    final loc = MaterialLocalizations.of(context);
    final time = loc.formatTimeOfDay(TimeOfDay.fromDateTime(dt));
    final date = loc.formatMediumDate(dt);
    return '$date · $time';
  }

  String _relativeTime(DateTime dt) {
    final diff = DateTime.now().difference(dt);
    if (diff.inMinutes < 1) return 'Just now';
    if (diff.inMinutes < 60) return '${diff.inMinutes}m ago';
    if (diff.inHours < 24) return '${diff.inHours}h ago';
    return '${diff.inDays}d ago';
  }

  // ── Modal Forms ────────────────────────────────────────────────────────────

  Future<void> _showAddMedicineSheet(CareMember member) async {
    final nameController = TextEditingController();
    final dosageController = TextEditingController();
    TimeOfDay selectedTime = const TimeOfDay(hour: 9, minute: 0);

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (sheetCtx) => StatefulBuilder(
        builder: (ctx, setSheetState) {
          final timeLabel = MaterialLocalizations.of(ctx).formatTimeOfDay(selectedTime);
          return Padding(
            padding: EdgeInsets.fromLTRB(
              20,
              0,
              20,
              MediaQuery.viewInsetsOf(ctx).bottom + 24,
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  'Add medicine reminder',
                  style: Theme.of(ctx).textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(height: 14),
                TextField(
                  controller: nameController,
                  decoration: const InputDecoration(
                    labelText: 'Medicine name',
                    hintText: 'e.g. Metformin',
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: dosageController,
                  decoration: const InputDecoration(
                    labelText: 'Dosage / note',
                    hintText: 'e.g. 500 mg · After breakfast',
                  ),
                ),
                const SizedBox(height: 12),
                OutlinedButton.icon(
                  onPressed: () async {
                    final picked = await showTimePicker(
                      context: ctx,
                      initialTime: selectedTime,
                    );
                    if (picked != null) {
                      setSheetState(() => selectedTime = picked);
                    }
                  },
                  icon: const Icon(Icons.schedule_rounded),
                  label: Text('Time: $timeLabel'),
                ),
                const SizedBox(height: 16),
                ElevatedButton(
                  onPressed: () {
                    final name = nameController.text.trim();
                    final dosage = dosageController.text.trim();
                    if (name.isEmpty) {
                      _showSnack('Please enter the medicine name.');
                      return;
                    }
                    final cleanDosage = dosage.isEmpty ? '1 dose' : dosage;
                    Navigator.of(sheetCtx).pop();
                    if (_careApi != null && !member.id.startsWith('demo-')) {
                      _mutateCare(
                        member,
                        (api) => api.addMedicine(
                          member.id,
                          name: name,
                          dosage: cleanDosage,
                          time: timeLabel,
                        ),
                        successMessage:
                            'Medicine reminder saved for ${member.name}.',
                      );
                    } else {
                      setState(() {
                        _store.addMedicine(
                          member,
                          name: name,
                          dosage: cleanDosage,
                          time: timeLabel,
                        );
                      });
                      _showSnack('Medicine reminder added for ${member.name}.');
                    }
                  },
                  child: const Text('Save reminder'),
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  Future<void> _showAddAppointmentSheet(CareMember member) async {
    final doctorController = TextEditingController();
    final hospitalController = TextEditingController();
    DateTime selectedDate = DateTime.now().add(const Duration(days: 1));
    TimeOfDay selectedTime = const TimeOfDay(hour: 10, minute: 30);
    bool reminderEnabled = true;

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (sheetCtx) => StatefulBuilder(
        builder: (ctx, setSheetState) {
          final loc = MaterialLocalizations.of(ctx);
          return Padding(
            padding: EdgeInsets.fromLTRB(
              20,
              0,
              20,
              MediaQuery.viewInsetsOf(ctx).bottom + 24,
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  'Add doctor appointment',
                  style: Theme.of(ctx).textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(height: 14),
                TextField(
                  controller: doctorController,
                  decoration: const InputDecoration(
                    labelText: 'Doctor name',
                    hintText: 'e.g. Dr. Ramesh Kumar',
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: hospitalController,
                  decoration: const InputDecoration(
                    labelText: 'Hospital / clinic',
                    hintText: 'e.g. City Care Hospital',
                  ),
                ),
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: () async {
                          final picked = await showDatePicker(
                            context: ctx,
                            initialDate: selectedDate,
                            firstDate: DateTime.now(),
                            lastDate: DateTime.now().add(
                              const Duration(days: 365),
                            ),
                          );
                          if (picked != null) {
                            setSheetState(() => selectedDate = picked);
                          }
                        },
                        icon: const Icon(Icons.calendar_today_outlined, size: 18),
                        label: Text(
                          loc.formatShortDate(selectedDate),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: () async {
                          final picked = await showTimePicker(
                            context: ctx,
                            initialTime: selectedTime,
                          );
                          if (picked != null) {
                            setSheetState(() => selectedTime = picked);
                          }
                        },
                        icon: const Icon(Icons.schedule_rounded, size: 18),
                        label: Text(
                          loc.formatTimeOfDay(selectedTime),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Reminder before appointment'),
                  subtitle: const Text('1 hour prior (local preview)'),
                  value: reminderEnabled,
                  onChanged: (v) => setSheetState(() => reminderEnabled = v),
                ),
                const SizedBox(height: 10),
                ElevatedButton(
                  onPressed: () {
                    final doctor = doctorController.text.trim();
                    final hospital = hospitalController.text.trim();
                    if (doctor.isEmpty) {
                      _showSnack('Please enter the doctor name.');
                      return;
                    }
                    final dt = DateTime(
                      selectedDate.year,
                      selectedDate.month,
                      selectedDate.day,
                      selectedTime.hour,
                      selectedTime.minute,
                    );
                    final cleanHospital = hospital.isEmpty ? 'Clinic' : hospital;
                    Navigator.of(sheetCtx).pop();
                    if (_careApi != null && !member.id.startsWith('demo-')) {
                      _mutateCare(
                        member,
                        (api) => api.addAppointment(
                          member.id,
                          doctorName: doctor,
                          hospital: cleanHospital,
                          dateTime: dt,
                          reminderEnabled: reminderEnabled,
                        ),
                        successMessage:
                            'Appointment saved for ${member.name}.',
                      );
                    } else {
                      setState(() {
                        _store.addAppointment(
                          member,
                          doctorName: doctor,
                          hospital: cleanHospital,
                          dateTime: dt,
                          reminderEnabled: reminderEnabled,
                        );
                      });
                      _showSnack('Appointment saved for ${member.name}.');
                    }
                  },
                  child: const Text('Save appointment'),
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  Future<void> _showAddTaskSheet(CareMember member) async {
    final titleController = TextEditingController();
    final targetController = TextEditingController();
    String category = 'water';

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (sheetCtx) => StatefulBuilder(
        builder: (ctx, setSheetState) => Padding(
          padding: EdgeInsets.fromLTRB(
            20,
            0,
            20,
            MediaQuery.viewInsetsOf(ctx).bottom + 24,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                'Add daily care task',
                style: Theme.of(ctx).textTheme.titleMedium?.copyWith(
                  fontWeight: FontWeight.w800,
                ),
              ),
              const SizedBox(height: 14),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final item in const [
                    ('water', 'Water'),
                    ('walk', 'Walk'),
                    ('exercise', 'Exercise'),
                    ('meals', 'Meals'),
                    ('sleep', 'Sleep'),
                  ])
                    ChoiceChip(
                      label: Text(item.$2),
                      selected: category == item.$1,
                      onSelected: (_) => setSheetState(() => category = item.$1),
                    ),
                ],
              ),
              const SizedBox(height: 12),
              TextField(
                controller: titleController,
                decoration: const InputDecoration(
                  labelText: 'Task title',
                  hintText: 'e.g. Evening walk',
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: targetController,
                decoration: const InputDecoration(
                  labelText: 'Goal / note',
                  hintText: 'e.g. 20 minutes',
                ),
              ),
              const SizedBox(height: 16),
              ElevatedButton(
                onPressed: () {
                  final title = titleController.text.trim();
                  if (title.isEmpty) {
                    _showSnack('Please enter a task title.');
                    return;
                  }
                  final cleanTarget = targetController.text.trim().isEmpty
                      ? 'Daily goal'
                      : targetController.text.trim();
                  Navigator.of(sheetCtx).pop();
                  if (_careApi != null && !member.id.startsWith('demo-')) {
                    _mutateCare(
                      member,
                      (api) => api.addTask(
                        member.id,
                        title: title,
                        category: category,
                        target: cleanTarget,
                      ),
                      successMessage: 'Task saved for ${member.name}.',
                    );
                  } else {
                    setState(() {
                      _store.addTask(
                        member,
                        title: title,
                        category: category,
                        target: cleanTarget,
                      );
                    });
                    _showSnack('Task added for ${member.name}.');
                  }
                },
                child: const Text('Save task'),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _showAddContactSheet(CareMember member) async {
    final nameController = TextEditingController();
    final relationController = TextEditingController();
    final phoneController = TextEditingController();

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (sheetCtx) => Padding(
        padding: EdgeInsets.fromLTRB(
          20,
          0,
          20,
          MediaQuery.viewInsetsOf(sheetCtx).bottom + 24,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              'Add emergency contact',
              style: Theme.of(sheetCtx).textTheme.titleMedium?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 14),
            TextField(
              controller: nameController,
              decoration: const InputDecoration(
                labelText: 'Contact name',
                hintText: 'e.g. Dr. Kumar / Son',
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: relationController,
              decoration: const InputDecoration(
                labelText: 'Relationship',
                hintText: 'e.g. Family / Doctor',
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: phoneController,
              keyboardType: TextInputType.phone,
              decoration: const InputDecoration(
                labelText: 'Phone number',
                hintText: 'e.g. +91 98765 43210',
              ),
            ),
            const SizedBox(height: 16),
            ElevatedButton(
              onPressed: () {
                final name = nameController.text.trim();
                final phone = phoneController.text.trim();
                if (name.isEmpty || phone.isEmpty) {
                  _showSnack('Please enter both name and phone number.');
                  return;
                }
                final cleanRelation = relationController.text.trim().isEmpty
                    ? 'Emergency'
                    : relationController.text.trim();
                Navigator.of(sheetCtx).pop();
                if (_careApi != null && !member.id.startsWith('demo-')) {
                  _mutateCare(
                    member,
                    (api) => api.addEmergencyContact(
                      member.id,
                      name: name,
                      relation: cleanRelation,
                      phone: phone,
                    ),
                    successMessage: 'Emergency contact saved.',
                  );
                } else {
                  setState(() {
                    _store.addEmergencyContact(
                      member,
                      name: name,
                      relation: cleanRelation,
                      phone: phone,
                    );
                  });
                  _showSnack('Emergency contact saved.');
                }
              },
              child: const Text('Save contact'),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _confirmSos(CareMember member, MemberCareData data) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogCtx) => AlertDialog(
        title: const Row(
          children: [
            Icon(Icons.emergency_rounded, color: Color(0xFFD92D20)),
            SizedBox(width: 8),
            Text('Send SOS Alert?'),
          ],
        ),
        content: Text(
          data.emergencyContacts.isEmpty
              ? 'No emergency contacts are configured yet. Add a contact first.'
              : 'This will prepare an alert for ${data.emergencyContacts.length} configured contact(s) for ${member.name}.\n\nNote: Live SMS/call dispatch is not connected yet — this logs a preview in Care history.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogCtx).pop(false),
            child: const Text('Cancel'),
          ),
          if (data.emergencyContacts.isNotEmpty)
            FilledButton(
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFFD92D20),
                foregroundColor: Colors.white,
              ),
              onPressed: () => Navigator.of(dialogCtx).pop(true),
              child: const Text('Trigger preview'),
            ),
        ],
      ),
    );
    if (confirmed == true && mounted) {
      if (_careApi != null && !member.id.startsWith('demo-')) {
        await _mutateCare(
          member,
          (api) => api.logSosPreview(member.id),
          successMessage: 'SOS preview logged in Care history (no SMS sent).',
        );
      } else {
        setState(() => _store.logSosPreview(member));
        _showSnack('SOS preview logged in Care history (no SMS sent).');
      }
    }
  }

  // ── Reusable Card Helpers ──────────────────────────────────────────────────

  Widget _surfaceCard({required Widget child, EdgeInsetsGeometry? padding}) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;
    return Container(
      padding: padding,
      decoration: BoxDecoration(
        color: colors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(
          color: dark
              ? colors.outlineVariant
              : colors.outlineVariant.withValues(alpha: 0.75),
        ),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: dark ? 0.2 : 0.035),
            blurRadius: 12,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      clipBehavior: Clip.antiAlias,
      child: child,
    );
  }

  Widget _sectionTitle(
    String title, {
    String? actionLabel,
    VoidCallback? onAction,
  }) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Row(
      children: [
        Expanded(
          child: Text(
            title,
            style: theme.textTheme.titleMedium?.copyWith(
              color: colors.onSurface,
              fontWeight: FontWeight.w800,
              fontSize: 18,
            ),
          ),
        ),
        if (actionLabel != null && onAction != null)
          TextButton.icon(
            onPressed: onAction,
            icon: const Icon(Icons.add_rounded, size: 18),
            label: Text(actionLabel),
            style: TextButton.styleFrom(
              foregroundColor: colors.primary,
              textStyle: const TextStyle(fontWeight: FontWeight.w700),
            ),
          ),
      ],
    );
  }

  Widget _badgePill(String label, {Color? bg, Color? fg}) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: bg ?? colors.secondary,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        label,
        style: TextStyle(
          color: fg ?? colors.onSurface,
          fontSize: 11.5,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }

  // ── Tab Views ──────────────────────────────────────────────────────────────

  Widget _dailySection(CareMember member, MemberCareData data) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;
    final peachBg = dark
        ? DashboardColors.darkPeachBackground
        : DashboardColors.lightPeachBackground;
    final peachIcon = dark
        ? DashboardColors.darkPeachIcon
        : DashboardColors.lightPeachIcon;
    final takenBg = dark
        ? DashboardColors.darkTakenBackground
        : DashboardColors.lightTakenBackground;
    final takenFg = dark
        ? DashboardColors.darkTakenText
        : DashboardColors.lightTakenText;
    final skipBg = dark
        ? DashboardColors.darkUpcomingBackground
        : DashboardColors.lightUpcomingBackground;
    final skipFg = dark
        ? DashboardColors.darkUpcomingText
        : DashboardColors.lightUpcomingText;

    final doneCount = data.tasks.where((t) => t.completed).length;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // 1. Medicine Reminders
        _sectionTitle(
          'Medicine reminders',
          actionLabel: 'Add',
          onAction: () => _showAddMedicineSheet(member),
        ),
        const SizedBox(height: 6),
        if (data.medicines.isEmpty)
          _surfaceCard(
            padding: const EdgeInsets.all(16),
            child: const Text('No medicine reminders added yet.'),
          )
        else
          for (final med in data.medicines) ...[
            _surfaceCard(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Container(
                        width: 44,
                        height: 44,
                        decoration: BoxDecoration(
                          color: peachBg,
                          borderRadius: BorderRadius.circular(12),
                        ),
                        child: Icon(
                          Icons.medication_outlined,
                          color: peachIcon,
                        ),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              med.name,
                              style: theme.textTheme.titleSmall?.copyWith(
                                fontWeight: FontWeight.w800,
                              ),
                            ),
                            Text(
                              med.dosage,
                              style: theme.textTheme.bodySmall?.copyWith(
                                color: colors.onSurfaceVariant,
                              ),
                            ),
                          ],
                        ),
                      ),
                      _badgePill(
                        med.time,
                        bg: colors.secondary,
                        fg: colors.onSurface,
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      if (med.status != MedicineStatus.pending)
                        _badgePill(
                          med.status == MedicineStatus.taken
                              ? 'Taken'
                              : 'Skipped',
                          bg: med.status == MedicineStatus.taken
                              ? takenBg
                              : skipBg,
                          fg: med.status == MedicineStatus.taken
                              ? takenFg
                              : skipFg,
                        )
                      else
                        _badgePill('Pending'),
                      const Spacer(),
                      TextButton.icon(
                        onPressed: _savingCare
                            ? null
                            : () {
                                if (_careApi != null &&
                                    !member.id.startsWith('demo-')) {
                                  _mutateCare(
                                    member,
                                    (api) => api.setMedicineStatus(
                                      member.id,
                                      med.id,
                                      MedicineStatus.taken,
                                    ),
                                  );
                                } else {
                                  setState(
                                    () => _store.setMedicineStatus(
                                      member,
                                      med.id,
                                      MedicineStatus.taken,
                                    ),
                                  );
                                }
                              },
                        icon: Icon(
                          Icons.check_circle_outline_rounded,
                          size: 18,
                          color: takenFg,
                        ),
                        label: Text('Taken', style: TextStyle(color: takenFg)),
                        style: TextButton.styleFrom(
                          visualDensity: VisualDensity.compact,
                        ),
                      ),
                      TextButton.icon(
                        onPressed: _savingCare
                            ? null
                            : () {
                                if (_careApi != null &&
                                    !member.id.startsWith('demo-')) {
                                  _mutateCare(
                                    member,
                                    (api) => api.setMedicineStatus(
                                      member.id,
                                      med.id,
                                      MedicineStatus.skipped,
                                    ),
                                  );
                                } else {
                                  setState(
                                    () => _store.setMedicineStatus(
                                      member,
                                      med.id,
                                      MedicineStatus.skipped,
                                    ),
                                  );
                                }
                              },
                        icon: Icon(
                          Icons.cancel_outlined,
                          size: 18,
                          color: skipFg,
                        ),
                        label: Text('Skip', style: TextStyle(color: skipFg)),
                        style: TextButton.styleFrom(
                          visualDensity: VisualDensity.compact,
                        ),
                      ),
                      if (_careApi != null && !member.id.startsWith('demo-'))
                        IconButton(
                          tooltip: 'Delete reminder',
                          visualDensity: VisualDensity.compact,
                          onPressed: _savingCare
                              ? null
                              : () => _mutateCare(
                                  member,
                                  (api) =>
                                      api.deleteMedicine(member.id, med.id),
                                ),
                          icon: Icon(
                            Icons.delete_outline_rounded,
                            size: 18,
                            color: colors.onSurfaceVariant,
                          ),
                        ),
                    ],
                  ),
                ],
              ),
            ),
            const SizedBox(height: 10),
          ],
        const SizedBox(height: 12),

        // 2. Daily Care Tasks
        _sectionTitle(
          'Daily care tasks ($doneCount/${data.tasks.length})',
          actionLabel: 'Add',
          onAction: () => _showAddTaskSheet(member),
        ),
        const SizedBox(height: 6),
        _surfaceCard(
          padding: const EdgeInsets.all(10),
          child: Column(
            children: [
              for (var i = 0; i < data.tasks.length; i++) ...[
                if (i > 0) Divider(height: 1, color: colors.outlineVariant),
                InkWell(
                  borderRadius: BorderRadius.circular(12),
                  onTap: () {
                    final task = data.tasks[i];
                    if (_careApi != null && !member.id.startsWith('demo-')) {
                      _mutateCare(
                        member,
                        (api) => api.setTaskCompleted(
                          member.id,
                          task.id,
                          completed: !task.completed,
                        ),
                      );
                    } else {
                      setState(() => _store.toggleTask(member, task.id));
                    }
                  },
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 6,
                      vertical: 8,
                    ),
                    child: Row(
                      children: [
                        Container(
                          width: 40,
                          height: 40,
                          decoration: BoxDecoration(
                            color: data.tasks[i].completed ? takenBg : peachBg,
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: Icon(
                            data.tasks[i].icon,
                            size: 20,
                            color: data.tasks[i].completed
                                ? takenFg
                                : peachIcon,
                          ),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                data.tasks[i].title,
                                style: theme.textTheme.titleSmall?.copyWith(
                                  fontWeight: FontWeight.w700,
                                  decoration: data.tasks[i].completed
                                      ? TextDecoration.lineThrough
                                      : null,
                                ),
                              ),
                              Text(
                                data.tasks[i].target,
                                style: theme.textTheme.bodySmall?.copyWith(
                                  color: colors.onSurfaceVariant,
                                ),
                              ),
                            ],
                          ),
                        ),
                        Checkbox(
                          value: data.tasks[i].completed,
                          onChanged: _savingCare
                              ? null
                              : (_) {
                                  final task = data.tasks[i];
                                  if (_careApi != null &&
                                      !member.id.startsWith('demo-')) {
                                    _mutateCare(
                                      member,
                                      (api) => api.setTaskCompleted(
                                        member.id,
                                        task.id,
                                        completed: !task.completed,
                                      ),
                                    );
                                  } else {
                                    setState(
                                      () => _store.toggleTask(member, task.id),
                                    );
                                  }
                                },
                        ),
                        if (_careApi != null && !member.id.startsWith('demo-'))
                          IconButton(
                            tooltip: 'Delete task',
                            visualDensity: VisualDensity.compact,
                            onPressed: _savingCare
                                ? null
                                : () => _mutateCare(
                                    member,
                                    (api) => api.deleteTask(
                                      member.id,
                                      data.tasks[i].id,
                                    ),
                                  ),
                            icon: Icon(
                              Icons.delete_outline_rounded,
                              size: 18,
                              color: colors.onSurfaceVariant,
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 16),

        // 3. Doctor Appointments
        _sectionTitle(
          'Doctor appointments',
          actionLabel: 'Add',
          onAction: () => _showAddAppointmentSheet(member),
        ),
        const SizedBox(height: 6),
        if (data.appointments.isEmpty)
          _surfaceCard(
            padding: const EdgeInsets.all(16),
            child: const Text('No upcoming appointments.'),
          )
        else
          for (final apt in data.appointments) ...[
            _surfaceCard(
              padding: const EdgeInsets.all(14),
              child: Row(
                children: [
                  Container(
                    width: 46,
                    height: 46,
                    decoration: BoxDecoration(
                      color: colors.secondary,
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Icon(
                      Icons.medical_services_outlined,
                      color: colors.primary,
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          apt.doctorName,
                          style: theme.textTheme.titleSmall?.copyWith(
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                        Text(
                          apt.hospital,
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: colors.onSurfaceVariant,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          _formatDateTime(apt.dateTime),
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: dark ? colors.primary : peachIcon,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    tooltip: apt.reminderEnabled
                        ? 'Disable reminder'
                        : 'Enable reminder',
                    onPressed: _savingCare
                        ? null
                        : () {
                            if (_careApi != null &&
                                !member.id.startsWith('demo-')) {
                              _mutateCare(
                                member,
                                (api) => api.toggleAppointmentReminder(
                                  member.id,
                                  apt.id,
                                  reminderEnabled: !apt.reminderEnabled,
                                ),
                              );
                            } else {
                              setState(
                                () => _store.toggleAppointmentReminder(
                                  member,
                                  apt.id,
                                ),
                              );
                            }
                          },
                    icon: Icon(
                      apt.reminderEnabled
                          ? Icons.notifications_active_rounded
                          : Icons.notifications_off_outlined,
                      color: apt.reminderEnabled
                          ? colors.primary
                          : colors.onSurfaceVariant,
                    ),
                  ),
                  if (_careApi != null && !member.id.startsWith('demo-'))
                    IconButton(
                      tooltip: 'Delete appointment',
                      visualDensity: VisualDensity.compact,
                      onPressed: _savingCare
                          ? null
                          : () => _mutateCare(
                              member,
                              (api) =>
                                  api.deleteAppointment(member.id, apt.id),
                            ),
                      icon: Icon(
                        Icons.delete_outline_rounded,
                        size: 18,
                        color: colors.onSurfaceVariant,
                      ),
                    ),
                ],
              ),
            ),
            const SizedBox(height: 10),
          ],
      ],
    );
  }

  Widget _monitorSection(CareMember member, MemberCareData data) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;
    final peachBg = dark
        ? DashboardColors.darkPeachBackground
        : DashboardColors.lightPeachBackground;
    final peachIcon = dark
        ? DashboardColors.darkPeachIcon
        : DashboardColors.lightPeachIcon;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // 5. Health Monitoring
        Row(
          children: [
            Expanded(
              child: Text(
                'Health monitoring',
                style: theme.textTheme.titleMedium?.copyWith(
                  fontWeight: FontWeight.w800,
                  fontSize: 18,
                ),
              ),
            ),
            _badgePill(
              data.deviceConnected ? 'Connected' : 'No device',
              bg: data.deviceConnected
                  ? DashboardColors.lightTakenBackground
                  : colors.secondary,
              fg: data.deviceConnected
                  ? DashboardColors.lightTakenText
                  : colors.onSurfaceVariant,
            ),
          ],
        ),
        const SizedBox(height: 8),
        LayoutBuilder(
          builder: (context, constraints) => Wrap(
            spacing: 12,
            runSpacing: 12,
            children: [
              for (final metric in data.metrics)
                SizedBox(
                  width: (constraints.maxWidth - 12) / 2,
                  child: _surfaceCard(
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Container(
                              width: 36,
                              height: 36,
                              decoration: BoxDecoration(
                                color: peachBg,
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Icon(
                                metric.icon,
                                size: 19,
                                color: peachIcon,
                              ),
                            ),
                            const Spacer(),
                            _badgePill(metric.status),
                          ],
                        ),
                        const SizedBox(height: 10),
                        Text(
                          '${metric.value} ${metric.unit}',
                          style: theme.textTheme.titleLarge?.copyWith(
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                        Text(
                          metric.label,
                          style: theme.textTheme.bodySmall?.copyWith(
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          'Updated ${_relativeTime(metric.recordedAt)}',
                          style: theme.textTheme.labelSmall?.copyWith(
                            color: colors.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 20),

        // 7. Location & Geofencing
        _sectionTitle('Location & geofencing'),
        const SizedBox(height: 8),
        _surfaceCard(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(
                    width: 44,
                    height: 44,
                    decoration: BoxDecoration(
                      color: colors.secondary,
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Icon(
                      Icons.location_on_outlined,
                      color: colors.primary,
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          data.safeZoneLabel,
                          style: theme.textTheme.titleSmall?.copyWith(
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                        Text(
                          'Radius: ${data.safeRadiusMeters.round()} m',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: colors.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                  ),
                  Switch(
                    value: data.locationConsent,
                    onChanged: _savingCare
                        ? null
                        : (v) {
                            if (_careApi != null &&
                                !member.id.startsWith('demo-')) {
                              _mutateCare(
                                member,
                                (api) => api.updateSafetySettings(
                                  member.id,
                                  locationConsent: v,
                                ),
                              );
                            } else {
                              setState(
                                () => _store.setLocationConsent(member, v),
                              );
                            }
                          },
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                data.locationConsent
                    ? 'Consent enabled (demo). Connect a GPS-supported device to activate live location and geofence exit alerts.'
                    : 'Enable consent to configure safe-area alerts. A device with GPS support is required for live tracking.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: colors.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 8),
              Slider(
                min: 250,
                max: 2000,
                divisions: 7,
                value: data.safeRadiusMeters,
                label: '${data.safeRadiusMeters.round()} m',
                onChanged: data.locationConsent
                    ? (v) {
                        if (_careApi != null &&
                            !member.id.startsWith('demo-')) {
                          setState(() {
                            _liveCareCache[member.id] = data.copyWith(
                              safeRadiusMeters: v,
                            );
                          });
                        } else {
                          setState(() => _store.setSafeRadius(member, v));
                        }
                      }
                    : null,
                onChangeEnd: data.locationConsent &&
                        _careApi != null &&
                        !member.id.startsWith('demo-')
                    ? (v) => _mutateCare(
                        member,
                        (api) => api.updateSafetySettings(
                          member.id,
                          safeRadiusMeters: v,
                        ),
                      )
                    : null,
              ),
            ],
          ),
        ),
        const SizedBox(height: 20),

        // 6. Emergency Contacts & SOS
        _sectionTitle(
          'Emergency contacts & SOS',
          actionLabel: 'Add',
          onAction: () => _showAddContactSheet(member),
        ),
        const SizedBox(height: 8),
        _surfaceCard(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SizedBox(
                height: 50,
                child: FilledButton.icon(
                  style: FilledButton.styleFrom(
                    backgroundColor: const Color(0xFFD92D20),
                    foregroundColor: Colors.white,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(14),
                    ),
                  ),
                  onPressed: () => _confirmSos(member, data),
                  icon: const Icon(Icons.emergency_rounded),
                  label: const Text(
                    'Emergency SOS Alert',
                    style: TextStyle(fontWeight: FontWeight.w800),
                  ),
                ),
              ),
              const SizedBox(height: 12),
              if (data.emergencyContacts.isEmpty)
                const Text('No emergency contacts saved yet.')
              else
                for (var i = 0; i < data.emergencyContacts.length; i++) ...[
                  if (i > 0) Divider(height: 1, color: colors.outlineVariant),
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    leading: CircleAvatar(
                      backgroundColor: peachBg,
                      foregroundColor: peachIcon,
                      child: const Icon(Icons.call_outlined, size: 19),
                    ),
                    title: Text(
                      data.emergencyContacts[i].name,
                      style: const TextStyle(fontWeight: FontWeight.w700),
                    ),
                    subtitle: Text(
                      '${data.emergencyContacts[i].relation} · ${data.emergencyContacts[i].phone}',
                    ),
                    trailing: IconButton(
                      tooltip: 'Remove contact',
                      onPressed: _savingCare
                          ? null
                          : () {
                              final contactId = data.emergencyContacts[i].id;
                              if (_careApi != null &&
                                  !member.id.startsWith('demo-')) {
                                _mutateCare(
                                  member,
                                  (api) => api.deleteEmergencyContact(
                                    member.id,
                                    contactId,
                                  ),
                                );
                              } else {
                                setState(
                                  () => _store.removeEmergencyContact(
                                    member,
                                    contactId,
                                  ),
                                );
                              }
                            },
                      icon: const Icon(Icons.delete_outline_rounded),
                    ),
                  ),
                ],
            ],
          ),
        ),
      ],
    );
  }

  Widget _historySection(MemberCareData data) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;
    final peachBg = dark
        ? DashboardColors.darkPeachBackground
        : DashboardColors.lightPeachBackground;
    final peachIcon = dark
        ? DashboardColors.darkPeachIcon
        : DashboardColors.lightPeachIcon;

    final filtered = data.history
        .where((e) => _historyFilter == null || e.type == _historyFilter)
        .toList();

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _sectionTitle('Care history'),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            ChoiceChip(
              label: const Text('All'),
              selected: _historyFilter == null,
              onSelected: (_) => setState(() => _historyFilter = null),
            ),
            ChoiceChip(
              label: const Text('Medicines'),
              selected: _historyFilter == CareHistoryType.medicine,
              onSelected: (_) =>
                  setState(() => _historyFilter = CareHistoryType.medicine),
            ),
            ChoiceChip(
              label: const Text('Tasks'),
              selected: _historyFilter == CareHistoryType.task,
              onSelected: (_) =>
                  setState(() => _historyFilter = CareHistoryType.task),
            ),
            ChoiceChip(
              label: const Text('Appointments'),
              selected: _historyFilter == CareHistoryType.appointment,
              onSelected: (_) =>
                  setState(() => _historyFilter = CareHistoryType.appointment),
            ),
            ChoiceChip(
              label: const Text('SOS'),
              selected: _historyFilter == CareHistoryType.sos,
              onSelected: (_) =>
                  setState(() => _historyFilter = CareHistoryType.sos),
            ),
          ],
        ),
        const SizedBox(height: 12),
        if (filtered.isEmpty)
          _surfaceCard(
            padding: const EdgeInsets.all(20),
            child: const Text(
              'No care history entries match this filter yet.',
              textAlign: TextAlign.center,
            ),
          )
        else
          for (final entry in filtered) ...[
            _surfaceCard(
              padding: const EdgeInsets.all(14),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Container(
                    width: 42,
                    height: 42,
                    decoration: BoxDecoration(
                      color: entry.type == CareHistoryType.sos
                          ? const Color(0xFFFEE4E2)
                          : peachBg,
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Icon(
                      switch (entry.type) {
                        CareHistoryType.medicine => Icons.medication_outlined,
                        CareHistoryType.task =>
                          Icons.check_circle_outline_rounded,
                        CareHistoryType.appointment =>
                          Icons.calendar_today_outlined,
                        CareHistoryType.sos => Icons.emergency_rounded,
                      },
                      size: 20,
                      color: entry.type == CareHistoryType.sos
                          ? const Color(0xFFD92D20)
                          : peachIcon,
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          entry.title,
                          style: theme.textTheme.titleSmall?.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          entry.detail,
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: colors.onSurfaceVariant,
                          ),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          _formatDateTime(entry.timestamp),
                          style: theme.textTheme.labelSmall?.copyWith(
                            color: colors.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                  ),
                  _badgePill(entry.badge),
                ],
              ),
            ),
            const SizedBox(height: 10),
          ],
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final member = _selectedMember;
    final data = _dataFor(member);
    final isLive = _careApi != null && !member.id.startsWith('demo-');
    final keyboardOpen = MediaQuery.viewInsetsOf(context).bottom > 0;

    return Scaffold(
      floatingActionButtonLocation: keyboardOpen
          ? null
          : FloatingActionButtonLocation.centerDocked,
      floatingActionButton: keyboardOpen
          ? null
          : ReportAssistantDockButton(onPressed: _openReportAssistant),
      bottomNavigationBar: const AppBottomNavigation(selectedIndex: 2),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: () => isLive ? _loadCareFor(member) : _initMembers(),
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.fromLTRB(18, 16, 18, 56),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // Header
              Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'Care',
                          style: theme.textTheme.headlineMedium?.copyWith(
                            color: colors.onSurface,
                            fontWeight: FontWeight.w800,
                            letterSpacing: -0.4,
                          ),
                        ),
                        Text(
                          'Daily care for ${member.name}',
                          style: theme.textTheme.bodyMedium?.copyWith(
                            color: colors.onSurfaceVariant,
                            fontWeight: FontWeight.w500,
                          ),
                        ),
                      ],
                    ),
                  ),
                  FilledButton.icon(
                    style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFFD92D20),
                      foregroundColor: Colors.white,
                      minimumSize: const Size(0, 40),
                      padding: const EdgeInsets.symmetric(horizontal: 14),
                      shape: const StadiumBorder(),
                    ),
                    onPressed: () => _confirmSos(member, data),
                    icon: const Icon(Icons.emergency_rounded, size: 18),
                    label: const Text(
                      'SOS',
                      style: TextStyle(fontWeight: FontWeight.w800),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),

              // Notice banner
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 9,
                ),
                decoration: BoxDecoration(
                  color: colors.secondary,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Row(
                  children: [
                    Icon(
                      Icons.info_outline_rounded,
                      size: 18,
                      color: colors.onSurface,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        isLive
                            ? 'Care data saved to your account · Wearable vitals, live SMS & GPS alerts are not connected yet.'
                            : 'Local care preview · Reminders, vitals, SOS & GPS are not synced to devices yet.',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: colors.onSurface,
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 14),

              if (_loadingMembers || _loadingCare || _savingCare)
                const Padding(
                  padding: EdgeInsets.only(bottom: 10),
                  child: LinearProgressIndicator(),
                ),
              if (_careError != null && isLive)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          _careError!,
                          style: TextStyle(color: colors.error, fontSize: 12.5),
                        ),
                      ),
                      TextButton(
                        onPressed: () => _members.isEmpty
                            ? _initMembers(forceRefresh: true)
                            : _loadCareFor(member),
                        child: const Text('Retry'),
                      ),
                    ],
                  ),
                ),
              if (_members.isNotEmpty)
                Align(
                  alignment: Alignment.centerLeft,
                  child: ProfileSwitcherDropdown(
                    options: [
                      for (final m in _members)
                        ProfileSwitcherOption(
                          id: m.id,
                          label: m.shortLabel,
                        ),
                    ],
                    selectedId: member.id,
                    onSelected: (id) {
                      final idx = _members.indexWhere((m) => m.id == id);
                      if (idx < 0) return;
                      final labRepo = widget.labReportsRepository;
                      if (labRepo != null) {
                        labRepo.selectPatient(_members[idx].id);
                      } else {
                        widget.demoSetup?.selectProfile(idx);
                      }
                      setState(() {
                        _selectedMemberIndex = idx;
                        _historyFilter = null;
                      });
                      if (labRepo != null) {
                        _loadCareFor(_members[idx]);
                      }
                    },
                  ),
                ),
              const SizedBox(height: 16),

              // Segmented View Switcher
              Container(
                padding: const EdgeInsets.all(4),
                decoration: BoxDecoration(
                  color: colors.secondary,
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Row(
                  children: [
                    for (final tab in const [
                      (_CareTab.daily, 'Daily'),
                      (_CareTab.monitor, 'Monitor'),
                      (_CareTab.history, 'History'),
                    ])
                      Expanded(
                        child: Material(
                          color: _activeTab == tab.$1
                              ? colors.surface
                              : Colors.transparent,
                          borderRadius: BorderRadius.circular(10),
                          clipBehavior: Clip.antiAlias,
                          child: InkWell(
                            onTap: () => setState(() => _activeTab = tab.$1),
                            child: Padding(
                              padding: const EdgeInsets.symmetric(vertical: 10),
                              child: Text(
                                tab.$2,
                                textAlign: TextAlign.center,
                                style: TextStyle(
                                  color: _activeTab == tab.$1
                                      ? colors.primary
                                      : colors.onSurfaceVariant,
                                  fontWeight: _activeTab == tab.$1
                                      ? FontWeight.w800
                                      : FontWeight.w600,
                                  fontSize: 14,
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 18),

              // Active tab body
              switch (_activeTab) {
                _CareTab.daily => _dailySection(member, data),
                _CareTab.monitor => _monitorSection(member, data),
                _CareTab.history => _historySection(data),
              },
            ],
          ),
        ),
        ),
      ),
    );
  }
}

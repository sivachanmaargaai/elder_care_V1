import 'package:flutter/material.dart';
import '../../../family/family_connections_screen.dart';
import '../../../family/family_repository.dart';

import '../../../../app/theme/dashboard_colors.dart';
import '../../../../core/constants/app_dimensions.dart';
import '../../../../core/constants/app_spacing.dart';
import '../../../../core/responsive/responsive_layout.dart';
import '../../../../shared/widgets/app_bottom_navigation.dart';
import '../../../../shared/widgets/profile_switcher_dropdown.dart';
import '../../../onboarding/domain/family_setup.dart';
import '../../../records/data/repositories/lab_report_api_repository.dart';
import '../../../records/domain/entities/lab_report.dart';
import '../../../records/presentation/screens/report_assistant_screen.dart';
import '../../data/repositories/dashboard_mock_repository.dart';
import '../../domain/entities/dashboard_data.dart';
import '../../domain/repositories/dashboard_repository.dart';

class FamilyDashboardScreen extends StatefulWidget {
  final DashboardRepository repository;
  final LabReportApiRepository? labReportsRepository;
  final FamilySetupStore? demoSetup;
  final bool showDemoNotice;

  const FamilyDashboardScreen({
    super.key,
    required this.repository,
    this.labReportsRepository,
    this.demoSetup,
    this.showDemoNotice = false,
  });

  @override
  State<FamilyDashboardScreen> createState() => _FamilyDashboardScreenState();
}

class _FamilyDashboardScreenState extends State<FamilyDashboardScreen> {
  bool _openingAssistant = false;
  late final FamilyRepository? _family = widget.labReportsRepository == null
      ? null
      : FamilyRepository(widget.labReportsRepository!.auth);
  late Future<List<FamilyConnection>>? _connections = _family?.list();
  late Future<DashboardData> _dashboardFuture;
  List<PatientChoice> _livePatients = const [];
  bool _loadingLivePatients = false;
  String? _selectedId;

  @override
  void initState() {
    super.initState();
    _dashboardFuture = widget.repository.fetchDashboard();
    widget.labReportsRepository?.activePatientId.addListener(
      _onProfileSelectionChanged,
    );
    widget.labReportsRepository?.profilesRevision.addListener(
      _onProfilesRevisionChanged,
    );
    widget.demoSetup?.selectedProfileIndex.addListener(_onDemoSelectionChanged);
    if (widget.labReportsRepository != null) {
      _loadLivePatients();
    }
  }

  @override
  void dispose() {
    widget.labReportsRepository?.activePatientId.removeListener(
      _onProfileSelectionChanged,
    );
    widget.labReportsRepository?.profilesRevision.removeListener(
      _onProfilesRevisionChanged,
    );
    widget.demoSetup?.selectedProfileIndex.removeListener(
      _onDemoSelectionChanged,
    );
    super.dispose();
  }

  void _onProfileSelectionChanged() {
    if (!mounted) return;
    setState(() {
      _selectedId = widget.labReportsRepository?.activePatientId.value;
    });
  }

  void _onProfilesRevisionChanged() {
    if (!mounted || widget.labReportsRepository == null) return;
    _loadLivePatients(forceRefresh: true);
  }

  void _onDemoSelectionChanged() {
    if (!mounted) return;
    setState(() {});
  }

  Future<void> _loadLivePatients({bool forceRefresh = false}) async {
    final labRepo = widget.labReportsRepository;
    if (labRepo == null) return;
    setState(() => _loadingLivePatients = true);
    try {
      final patients = await labRepo.fetchPatients(forceRefresh: forceRefresh);
      if (!mounted) return;
      final selected = labRepo.selectedPatient(patients);
      if (selected != null && labRepo.activePatientId.value != selected.id) {
        labRepo.selectPatient(selected.id);
      }
      setState(() {
        _livePatients = patients;
        _selectedId = selected?.id;
      });
    } catch (_) {
      // Keep dashboard usable even if the profile fetch temporarily fails.
    } finally {
      if (mounted) setState(() => _loadingLivePatients = false);
    }
  }

  void _retry() {
    setState(() {
      _dashboardFuture = widget.repository.fetchDashboard();
    });
    if (widget.labReportsRepository != null) {
      _loadLivePatients(forceRefresh: true);
    }
  }

  String _chipLabel(String name, String relationship) {
    final first = name.trim().isEmpty
        ? 'Member'
        : name.trim().split(RegExp(r'\s+')).first;
    final rel = relationship.trim().toLowerCase();
    final relLabel = switch (rel) {
      'self' || 'myself' => 'You',
      'other_dependent' => 'Other',
      _ =>
        rel.isEmpty
            ? ''
            : '${rel[0].toUpperCase()}${rel.substring(1).replaceAll('_', ' ')}',
    };
    if (relLabel.isEmpty || first.toLowerCase() == relLabel.toLowerCase()) {
      return first;
    }
    return '$first ($relLabel)';
  }

  DashboardData _resolvedDashboard(DashboardData base) {
    final repo = widget.repository;
    if (repo is! DashboardMockRepository) return base;

    final labRepo = widget.labReportsRepository;
    if (labRepo != null && _livePatients.isNotEmpty) {
      final selected = labRepo.selectedPatient(_livePatients)!;
      return repo.buildForProfile(
        profileKey: selected.id,
        profileName: selected.name,
        relationship: selected.relationship,
      );
    }

    final demoSetup = widget.demoSetup;
    if (labRepo == null && demoSetup != null) {
      final active = demoSetup.activeDemoProfile;
      return repo.buildForProfile(
        profileKey: active.id,
        profileName: active.name,
        relationship: active.relationship,
        overrideFamilyProfile: demoSetup.dashboardProfile,
      );
    }

    return base;
  }

  List<
    ({
      String id,
      String label,
      String relationship,
      bool selected,
      VoidCallback onTap,
    })
  >
  _profileSwitcherItems() {
    final labRepo = widget.labReportsRepository;
    if (labRepo != null && _livePatients.isNotEmpty) {
      final selected = labRepo.selectedPatient(_livePatients);
      final selectedId = _selectedId ?? selected?.id;
      return [
        for (final patient in _livePatients)
          (
            id: patient.id,
            label: _chipLabel(patient.name, patient.relationship),
            relationship: patient.relationship,
            selected: patient.id == selectedId,
            onTap: () {
              labRepo.selectPatient(patient.id);
              setState(() => _selectedId = patient.id);
            },
          ),
      ];
    }

    final demoSetup = widget.demoSetup;
    if (labRepo == null && demoSetup != null) {
      final items = demoSetup.effectiveDemoProfiles;
      final activeIdx = demoSetup.selectedProfileIndex.value.clamp(
        0,
        items.length - 1,
      );
      return [
        for (var i = 0; i < items.length; i++)
          (
            id: items[i].id,
            label: _chipLabel(items[i].name, items[i].relationship),
            relationship: items[i].relationship,
            selected: i == activeIdx,
            onTap: () {
              demoSetup.selectProfile(i);
              setState(() {});
            },
          ),
      ];
    }

    return const [];
  }

  void _showPending(String feature) {
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(content: Text('$feature screen will be added later.')),
      );
  }

  Future<void> _openReportAssistant() async {
    final labRepo = widget.labReportsRepository;
    if (labRepo == null || _openingAssistant) return;
    setState(() => _openingAssistant = true);
    try {
      final patients = await labRepo.fetchPatients();
      if (!mounted) return;
      if (patients.isEmpty) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(
            const SnackBar(
              content: Text(
                'Add a family member and upload a lab report first.',
              ),
            ),
          );
        return;
      }
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => ReportAssistantScreen(
            repository: labRepo,
            initialPatient: labRepo.selectedPatient(patients)!,
            patients: patients,
          ),
        ),
      );
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text(labErrorMessage(error))));
    } finally {
      if (mounted) {
        setState(() => _openingAssistant = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final hasAssistant = widget.labReportsRepository != null;
    final keyboardOpen = MediaQuery.viewInsetsOf(context).bottom > 0;
    return Scaffold(
      floatingActionButtonLocation: keyboardOpen
          ? null
          : FloatingActionButtonLocation.centerDocked,
      floatingActionButton: keyboardOpen
          ? null
          : ReportAssistantDockButton(
              onPressed: hasAssistant
                  ? _openReportAssistant
                  : () {
                      ScaffoldMessenger.of(context)
                        ..hideCurrentSnackBar()
                        ..showSnackBar(
                          const SnackBar(
                            content: Text(
                              'Sign in with the live backend to use AI Report Assistant.',
                            ),
                          ),
                        );
                    },
            ),
      body: SafeArea(
        child: FutureBuilder<DashboardData>(
          future: _dashboardFuture,
          builder: (context, snapshot) {
            if (snapshot.connectionState != ConnectionState.done) {
              return const Center(
                child: CircularProgressIndicator(
                  semanticsLabel: 'Loading family dashboard',
                ),
              );
            }

            if (snapshot.hasError) {
              return _messageState('Unable to load the dashboard.');
            }

            final baseData = snapshot.data;

            if (baseData == null || baseData.isEmpty) {
              return _messageState('No dashboard information available.');
            }

            final data = _resolvedDashboard(baseData);

            return SingleChildScrollView(
              padding: EdgeInsets.all(ResponsiveLayout.screenPadding(context)),
              child: Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(
                    maxWidth: AppDimensions.contentMaxWidth,
                  ),
                  child: _buildContent(data),
                ),
              ),
            );
          },
        ),
      ),
      bottomNavigationBar: const AppBottomNavigation(selectedIndex: 0),
    );
  }

  Widget _messageState(String message) {
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(AppSpacing.xl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(message, textAlign: TextAlign.center),
            const SizedBox(height: AppSpacing.lg),
            TextButton(onPressed: _retry, child: const Text('Try again')),
          ],
        ),
      ),
    );
  }

  Widget _buildContent(DashboardData data) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;
    final peachBg = dark
        ? DashboardColors.darkPeachBackground
        : DashboardColors.lightPeachBackground;
    final peachIcon = dark
        ? DashboardColors.darkPeachIcon
        : DashboardColors.lightPeachIcon;
    final timeAccent = dark ? colors.primary : DashboardColors.lightPeachIcon;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Header Row
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Good morning, ${data.userName}',
                    style: theme.textTheme.headlineSmall?.copyWith(
                      color: colors.onSurface,
                      fontWeight: FontWeight.w800,
                      letterSpacing: -0.3,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    'Your family’s care, in one place.',
                    style: theme.textTheme.bodyMedium?.copyWith(
                      color: colors.onSurface,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(width: AppSpacing.md),
            Tooltip(
              message: 'Open profile',
              child: InkWell(
                customBorder: const CircleBorder(),
                onTap: () => AppBottomNavigation.selectTab(context, 3),
                child: Container(
                  width: 48,
                  height: 48,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: dark ? colors.primary : colors.secondary,
                  ),
                  alignment: Alignment.center,
                  child: Text(
                    data.initials,
                    style: TextStyle(
                      color: dark ? colors.onPrimary : colors.onSurface,
                      fontWeight: FontWeight.w800,
                      fontSize: 16,
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: AppSpacing.md),
        if (_family != null)
          FutureBuilder<List<FamilyConnection>>(
            future: _connections,
            builder: (context, snapshot) {
              final pending =
                  snapshot.data?.where((link) => link.needsReview).length ?? 0;
              if (pending == 0) return const SizedBox.shrink();
              return Card(
                child: ListTile(
                  leading: const Icon(Icons.mark_email_unread_outlined),
                  title: Text(
                    pending == 1
                        ? 'Family invitation'
                        : '$pending family invitations',
                  ),
                  subtitle: const Text('Review requested permissions'),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () async {
                    await Navigator.of(context).push<void>(
                      MaterialPageRoute(
                        builder: (_) =>
                            FamilyConnectionsScreen(repository: _family),
                      ),
                    );
                    if (mounted) {
                      setState(() {
                        _connections = _family.list();
                      });
                    }
                  },
                ),
              );
            },
          ),
        if (widget.showDemoNotice) ...[
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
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
                    'Health readings and care reminders are sample data.',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: colors.onSurface,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: AppSpacing.md),
        ],
        if (_loadingLivePatients && _livePatients.isEmpty) ...[
          const Padding(
            padding: EdgeInsets.only(bottom: 10),
            child: LinearProgressIndicator(minHeight: 2),
          ),
        ],
        ...(() {
          final items = _profileSwitcherItems();
          if (items.isEmpty) return const <Widget>[];
          final active = items.firstWhere(
            (item) => item.selected,
            orElse: () => items.first,
          );
          return <Widget>[
            Align(
              alignment: Alignment.centerLeft,
              child: ProfileSwitcherDropdown(
                options: [
                  for (final item in items)
                    ProfileSwitcherOption(id: item.id, label: item.label),
                ],
                selectedId: active.id,
                onSelected: (id) {
                  for (final item in items) {
                    if (item.id == id) {
                      item.onTap();
                      break;
                    }
                  }
                },
              ),
            ),
            const SizedBox(height: AppSpacing.md),
          ];
        })(),
        // Care Profiles Card
        _surfaceCard(
          child: InkWell(
            borderRadius: BorderRadius.circular(18),
            onTap: () => AppBottomNavigation.selectTab(context, 3),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
              child: Row(
                children: [
                  Container(
                    width: 60,
                    height: 54,
                    decoration: BoxDecoration(
                      color: peachBg,
                      borderRadius: BorderRadius.circular(14),
                    ),
                    child: Icon(
                      Icons.groups_outlined,
                      size: 30,
                      color: peachIcon,
                    ),
                  ),
                  Container(
                    width: 1,
                    height: 44,
                    margin: const EdgeInsets.symmetric(horizontal: 14),
                    color: colors.outlineVariant,
                  ),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          data.familyProfile,
                          style: theme.textTheme.titleMedium?.copyWith(
                            color: colors.onSurface,
                            fontWeight: FontWeight.w800,
                          ),
                        ),
                        const SizedBox(height: 3),
                        Text(
                          'View profiles →',
                          style: theme.textTheme.bodyMedium?.copyWith(
                            color: dark ? colors.primary : colors.onSurface,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
        const SizedBox(height: AppSpacing.lg),
        // Health Overview Section Header
        Row(
          children: [
            Expanded(
              child: Text(
                'Health overview',
                style: theme.textTheme.titleLarge?.copyWith(
                  color: colors.onSurface,
                  fontWeight: FontWeight.w800,
                  letterSpacing: -0.2,
                ),
              ),
            ),
            _samplePill('Sample data'),
          ],
        ),
        const SizedBox(height: AppSpacing.sm),
        _vitals(data.vitals, peachBg: peachBg, peachIcon: peachIcon),
        const SizedBox(height: AppSpacing.lg),
        _trendCard(data.heartRateTrend, peachBg: peachBg, peachIcon: peachIcon),
        const SizedBox(height: AppSpacing.lg),
        _careCard(
          data.careTasks,
          peachBg: peachBg,
          peachIcon: peachIcon,
          timeAccent: timeAccent,
        ),
        const SizedBox(height: AppSpacing.lg),
        Text(
          'Sample data only · No live device is connected.',
          textAlign: TextAlign.center,
          style: theme.textTheme.bodySmall?.copyWith(
            color: colors.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: AppSpacing.xxl),
      ],
    );
  }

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
            color: Colors.black.withValues(alpha: dark ? 0.22 : 0.035),
            blurRadius: 12,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      clipBehavior: Clip.antiAlias,
      child: child,
    );
  }

  Widget _samplePill(String label) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: colors.secondary,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        label,
        style: TextStyle(
          color: colors.onSurface,
          fontSize: 11.5,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }

  Widget _vitals(
    List<VitalReading> readings, {
    required Color peachBg,
    required Color peachIcon,
  }) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final scale = MediaQuery.textScalerOf(context).scale(14) / 14;

        final columns = constraints.maxWidth >= 700
            ? 4
            : constraints.maxWidth < 300 || scale >= 1.5
            ? 1
            : 2;

        final width =
            (constraints.maxWidth - AppSpacing.md * (columns - 1)) / columns;

        return Wrap(
          spacing: AppSpacing.md,
          runSpacing: AppSpacing.md,
          children: [
            for (final reading in readings)
              SizedBox(
                width: width,
                child: _vitalCard(
                  reading,
                  peachBg: peachBg,
                  peachIcon: peachIcon,
                ),
              ),
          ],
        );
      },
    );
  }

  Widget _vitalCard(
    VitalReading reading, {
    required Color peachBg,
    required Color peachIcon,
  }) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;

    final icon = switch (reading.kind) {
      VitalKind.heartRate => Icons.monitor_heart_outlined,
      VitalKind.bloodPressure => Icons.bloodtype_outlined,
      VitalKind.temperature => Icons.thermostat_outlined,
      VitalKind.oxygen => Icons.air_rounded,
    };

    return _surfaceCard(
      padding: const EdgeInsets.all(12),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          Container(
            width: 44,
            height: 44,
            decoration: BoxDecoration(
              color: peachBg,
              borderRadius: BorderRadius.circular(12),
            ),
            child: Icon(icon, color: peachIcon, size: 22),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  reading.label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: colors.onSurface,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 3),
                _samplePill('Sample'),
                const SizedBox(height: 4),
                FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: Alignment.centerLeft,
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.baseline,
                    textBaseline: TextBaseline.alphabetic,
                    children: [
                      Text(
                        reading.value,
                        style: theme.textTheme.titleLarge?.copyWith(
                          color: colors.onSurface,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      const SizedBox(width: 3),
                      Text(
                        reading.unit,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: colors.onSurface,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _trendCard(
    List<TrendReading> readings, {
    required Color peachBg,
    required Color peachIcon,
  }) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;
    final maxBpm = readings.isEmpty
        ? 100
        : readings.map((r) => r.bpm).reduce((a, b) => a > b ? a : b);

    return _surfaceCard(
      padding: const EdgeInsets.all(AppSpacing.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  'Health trends',
                  style: theme.textTheme.titleLarge?.copyWith(
                    color: colors.onSurface,
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
              _samplePill('Sample data'),
            ],
          ),
          const SizedBox(height: AppSpacing.md),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Container(
                width: 30,
                height: 30,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: peachBg,
                ),
                child: Icon(
                  Icons.monitor_heart_outlined,
                  size: 16,
                  color: peachIcon,
                ),
              ),
              Text(
                'Heart rate',
                style: theme.textTheme.titleSmall?.copyWith(
                  color: colors.onSurface,
                  fontWeight: FontWeight.w700,
                ),
              ),
              Container(width: 1, height: 18, color: colors.outlineVariant),
              _samplePill('7 days'),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 4,
                ),
                decoration: BoxDecoration(
                  color: colors.secondary.withValues(alpha: 0.7),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(
                    color: colors.primary.withValues(alpha: 0.25),
                  ),
                ),
                child: Text(
                  'Trend & readings are sample data',
                  style: TextStyle(
                    color: colors.onSurface,
                    fontSize: 10.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: AppSpacing.lg),
          if (readings.isEmpty)
            const Text('No sample trend available.')
          else
            LayoutBuilder(
              builder: (context, constraints) {
                final scale = MediaQuery.textScalerOf(context).scale(14) / 14;
                final stack = constraints.maxWidth < 300 || scale >= 1.5;

                final latestLabel = Text(
                  '${readings.last.bpm} bpm',
                  style: theme.textTheme.headlineSmall?.copyWith(
                    color: colors.onSurface,
                    fontWeight: FontWeight.w800,
                  ),
                );

                final bars = Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    for (var index = 0; index < readings.length; index++)
                      Expanded(
                        child: Padding(
                          padding: EdgeInsets.only(
                            right: index == readings.length - 1 ? 0 : 8,
                          ),
                          child: Semantics(
                            label:
                                'Sample day ${index + 1}, '
                                '${readings[index].bpm} beats per minute',
                            child: ExcludeSemantics(
                              child: Column(
                                children: [
                                  SizedBox(
                                    height: 68,
                                    child: Align(
                                      alignment: Alignment.bottomCenter,
                                      child: FractionallySizedBox(
                                        widthFactor: 1,
                                        heightFactor:
                                            (readings[index].bpm /
                                                    (maxBpm == 0
                                                        ? 100
                                                        : maxBpm))
                                                .clamp(0.28, 1.0),
                                        child: DecoratedBox(
                                          decoration: BoxDecoration(
                                            color:
                                                readings[index].bpm >=
                                                    maxBpm * 0.92
                                                ? (dark
                                                      ? DashboardColors
                                                            .darkTrendPeak
                                                      : DashboardColors
                                                            .lightTrendPeak)
                                                : (dark
                                                      ? DashboardColors
                                                            .darkTrend
                                                      : DashboardColors
                                                            .lightTrend),
                                            borderRadius: BorderRadius.circular(
                                              6,
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  Text(
                                    readings[index].day,
                                    style: theme.textTheme.labelSmall?.copyWith(
                                      color: colors.onSurface,
                                      fontWeight: FontWeight.w700,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                  ],
                );

                if (stack) {
                  return Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      latestLabel,
                      const SizedBox(height: AppSpacing.md),
                      bars,
                    ],
                  );
                }

                return Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Padding(
                      padding: const EdgeInsets.only(bottom: 18, right: 16),
                      child: latestLabel,
                    ),
                    Expanded(child: bars),
                  ],
                );
              },
            ),
        ],
      ),
    );
  }

  Widget _careCard(
    List<CareTask> tasks, {
    required Color peachBg,
    required Color peachIcon,
    required Color timeAccent,
  }) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;

    return _surfaceCard(
      padding: const EdgeInsets.all(AppSpacing.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  'Today’s care',
                  style: theme.textTheme.titleLarge?.copyWith(
                    color: colors.onSurface,
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
              _samplePill('Sample data'),
            ],
          ),
          const SizedBox(height: AppSpacing.md),
          if (tasks.isEmpty)
            const Text('No care tasks available.')
          else
            for (var index = 0; index < tasks.length; index++) ...[
              if (index > 0) const SizedBox(height: 10),
              Material(
                color: dark ? colors.surfaceContainerHighest : colors.surface,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(14),
                  side: BorderSide(color: colors.outlineVariant),
                ),
                clipBehavior: Clip.antiAlias,
                child: InkWell(
                  onTap: () => _showPending(
                    '${tasks[index].title} (${tasks[index].status})',
                  ),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 11,
                    ),
                    child: Row(
                      children: [
                        Container(
                          width: 44,
                          height: 44,
                          decoration: BoxDecoration(
                            color: peachBg,
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: Icon(
                            tasks[index].isMedication
                                ? Icons.medication_outlined
                                : Icons.calendar_today_outlined,
                            color: peachIcon,
                            size: 22,
                          ),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                tasks[index].title,
                                style: theme.textTheme.titleSmall?.copyWith(
                                  color: colors.onSurface,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              const SizedBox(height: 2),
                              Text(
                                tasks[index].time,
                                style: theme.textTheme.bodySmall?.copyWith(
                                  color: timeAccent,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                            ],
                          ),
                        ),
                        Icon(
                          Icons.chevron_right_rounded,
                          color: colors.onSurface,
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ],
        ],
      ),
    );
  }
}

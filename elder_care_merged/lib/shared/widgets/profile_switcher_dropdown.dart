import 'package:flutter/material.dart';

/// Item displayed in [ProfileSwitcherDropdown].
class ProfileSwitcherOption {
  final String id;
  final String label;
  final String? menuLabel;

  const ProfileSwitcherOption({
    required this.id,
    required this.label,
    this.menuLabel,
  });
}

/// Shared family-profile dropdown pill placed consistently across Home,
/// Records, and Care pages (Profiles keeps its circular avatar picker).
class ProfileSwitcherDropdown extends StatelessWidget {
  final List<ProfileSwitcherOption> options;
  final String? selectedId;
  final ValueChanged<String> onSelected;
  final String fallbackLabel;

  const ProfileSwitcherDropdown({
    super.key,
    required this.options,
    required this.selectedId,
    required this.onSelected,
    this.fallbackLabel = 'All members',
  });

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    ProfileSwitcherOption? active;
    for (final option in options) {
      if (option.id == selectedId) {
        active = option;
        break;
      }
    }
    active ??= options.firstOrNull;
    final label = active?.label ?? fallbackLabel;

    return PopupMenuButton<String>(
      key: const ValueKey('profile_switcher_dropdown'),
      tooltip: 'Select family member',
      onSelected: (value) {
        Tooltip.dismissAllToolTips();
        onSelected(value);
      },
      itemBuilder: (_) => [
        for (final option in options)
          PopupMenuItem<String>(
            key: ValueKey('profile_switcher_option_${option.id}'),
            value: option.id,
            child: Row(
              children: [
                Icon(
                  option.id == active?.id
                      ? Icons.check_circle_rounded
                      : Icons.person_outline_rounded,
                  size: 18,
                  color: option.id == active?.id
                      ? colors.primary
                      : colors.onSurfaceVariant,
                ),
                const SizedBox(width: 8),
                Flexible(child: Text(option.menuLabel ?? option.label)),
              ],
            ),
          ),
      ],
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: colors.secondary,
          borderRadius: BorderRadius.circular(12),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              Icons.person_outline_rounded,
              size: 19,
              color: colors.onSurface,
            ),
            const SizedBox(width: 8),
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 160),
              child: Text(
                label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  color: colors.onSurface,
                  fontWeight: FontWeight.w700,
                  fontSize: 14.5,
                ),
              ),
            ),
            const SizedBox(width: 6),
            Icon(
              Icons.keyboard_arrow_down_rounded,
              size: 20,
              color: colors.onSurface,
            ),
          ],
        ),
      ),
    );
  }
}

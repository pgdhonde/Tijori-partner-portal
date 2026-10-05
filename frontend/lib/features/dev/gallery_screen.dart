import 'package:flutter/material.dart';
import 'package:tijori_partner/design_system/components/tj_button.dart';
import 'package:tijori_partner/design_system/components/tj_display.dart';
import 'package:tijori_partner/design_system/components/tj_feedback.dart';
import 'package:tijori_partner/design_system/components/tj_fields.dart';
import 'package:tijori_partner/design_system/components/tj_table.dart';
import 'package:tijori_partner/design_system/status_presenter.dart';
import 'package:tijori_partner/design_system/tokens.dart';

/// Every design-system component in one place. Debug builds only; the route
/// is not registered in release builds (see router.dart).
class GalleryScreen extends StatefulWidget {
  const GalleryScreen({super.key});

  @override
  State<GalleryScreen> createState() => _GalleryScreenState();
}

class _GalleryScreenState extends State<GalleryScreen> {
  TjSort _sort = const TjSort('name');
  DateTime? _date;
  String? _plan = 'Family Plus';

  static const _rows = [
    ('Mehta Family', 54, 'ACTIVE'),
    ('Rao Family', 81, 'PAUSED'),
    ('Iyer Family', 33, 'PENDING_CUSTOMER_ACCEPTANCE'),
  ];

  Widget _section(String title, List<Widget> children) => Padding(
    padding: const EdgeInsets.only(bottom: TjSpace.xxl),
    child: TjCard(
      title: title,
      child: Wrap(
        spacing: TjSpace.lg,
        runSpacing: TjSpace.lg,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: children,
      ),
    ),
  );

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Design system gallery (dev)')),
      body: ListView(
        padding: const EdgeInsets.all(TjSpace.xxl),
        children: [
          _section('Buttons', [
            TjButton(label: 'Primary', onPressed: () {}),
            TjButton(
              label: 'Secondary',
              variant: TjButtonVariant.secondary,
              onPressed: () {},
            ),
            TjButton(
              label: 'Text',
              variant: TjButtonVariant.text,
              onPressed: () {},
            ),
            TjButton(
              label: 'Remove access',
              variant: TjButtonVariant.danger,
              icon: Icons.block,
              onPressed: () => showTjConfirm(
                context,
                title: 'Remove access?',
                message: 'The family will need to approve again.',
                confirmLabel: 'Remove',
                destructive: true,
              ),
            ),
            const TjButton(label: 'Saving', busy: true, onPressed: null),
          ]),
          _section('Fields', [
            const SizedBox(width: 320, child: TjTextField(label: 'Work email')),
            const SizedBox(
              width: 320,
              child: TjTextField(
                label: 'Password',
                obscure: true,
                serverError: 'Choose a less predictable password.',
              ),
            ),
            SizedBox(
              width: 320,
              child: TjSelect<String>(
                label: 'Plan',
                value: _plan,
                options: const ['Family', 'Family Plus', 'Legacy'],
                labelOf: (p) => p,
                onChanged: (v) => setState(() => _plan = v),
              ),
            ),
            SizedBox(
              width: 320,
              child: TjDateField(
                label: 'Due date',
                value: _date,
                onChanged: (d) => setState(() => _date = d),
              ),
            ),
          ]),
          _section('Status', [
            for (final kind in StatusKind.values)
              for (final code in StatusPresenter.codes(kind))
                TjStatusChip(kind: kind, code: code),
          ]),
          _section('Feedback', [
            for (final tone in TjTone.values)
              SizedBox(
                width: 360,
                child: TjAlert('A ${tone.name} message.', tone: tone),
              ),
            TjButton(
              label: 'Show toast',
              variant: TjButtonVariant.secondary,
              onPressed: () => showTjToast(context, 'Saved.'),
            ),
          ]),
          _section('Stat tiles', const [
            SizedBox(
              width: 220,
              child: TjStatTile(label: 'Assigned families', value: '38'),
            ),
            SizedBox(
              width: 220,
              child: TjStatTile(
                label: 'Expiring permissions',
                value: '3',
                caption: 'in the next 7 days',
              ),
            ),
          ]),
          _section('States', const [
            SizedBox(
              width: 360,
              height: 260,
              child: TjEmptyState(
                title: 'No families yet',
                message: 'Invite a family to start working with them.',
              ),
            ),
            SizedBox(width: 360, height: 260, child: TjDeniedState()),
          ]),
          TjCard(
            title: 'Table',
            child: SizedBox(
              height: 260,
              child: TjTable<(String, int, String)>(
                columns: [
                  TjColumn(
                    label: 'Family',
                    cell: (r) => Text(r.$1),
                    flex: 3,
                    sortKey: 'name',
                  ),
                  TjColumn(
                    label: 'Readiness',
                    cell: (r) => Text('${r.$2}%'),
                    sortKey: 'readiness',
                  ),
                  TjColumn(
                    label: 'Link',
                    cell: (r) => Align(
                      alignment: Alignment.centerLeft,
                      child: TjStatusChip(
                        kind: StatusKind.familyLink,
                        code: r.$3,
                      ),
                    ),
                    flex: 2,
                  ),
                ],
                rows: _rows,
                rowKey: (r) => r.$1,
                sort: _sort,
                onSort: (s) => setState(() => _sort = s),
                onRowTap: (r) => showTjToast(context, 'Open ${r.$1}'),
                hasMore: true,
                onLoadMore: () {},
              ),
            ),
          ),
        ],
      ),
    );
  }
}

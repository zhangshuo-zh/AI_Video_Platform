"""确保增减菜单、路由混淆等回归不会因改用共享验收清单而漏检。"""
import unittest

if __package__:
    from . import navigation_contract as nav
else:
    import navigation_contract as nav


class NavigationContractTest(unittest.TestCase):
    def test_sidebar_preserves_names_and_multiplicity(self):
        labels = nav.PRIMARY_LABELS
        self.assertIn("交付中心", labels)
        self.assertTrue(nav.check_primary_navigation(reversed(labels))[0])
        for bad in (None, labels[1:], labels + ("未知",), labels + (labels[0],),
                    labels[1:] + (labels[1],), labels[1:] + ("未知",)):
            with self.subTest(labels=bad):
                self.assertFalse(nav.check_primary_navigation(bad)[0])

    def test_shot_is_hidden_but_measured_and_route_ids_are_unique(self):
        pages = [dict(id=str(i), label=label) for i, label in enumerate(nav.PRIMARY_LABELS)]
        shot = dict(id="shot", label="镜头工作台", hidden=True)
        nav.check_module_routes([*pages, shot])
        for invalid in (pages, [*pages, dict(shot, hidden=False)], [*pages, dict(shot, id="other")],
                        [*pages, shot, shot], [dict(pages[0], id="shot"), *pages[1:], shot]):
            with self.subTest(pages=invalid), self.assertRaises(AssertionError):
                nav.check_module_routes(invalid)


if __name__ == "__main__":
    unittest.main()

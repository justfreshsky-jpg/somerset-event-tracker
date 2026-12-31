"""End-to-end public fixtures, no network or live approvals."""
import json
import unittest
from unittest.mock import patch
import cloud_collect as cc
from test_overnight_programs import HOME, HEADER, run
from test_calendar_reach import checked, PAGE

HALL = {'@type':'Place', '@id':'#hall',
        'address':dict(streetAddress='12 Main St', postalCode='08817')}


def markup(graph):
    return '<script type="application/ld+json">' + json.dumps(graph) + '</script>'


def meetings(ref='#hall'):
    return [dict({'@type':'Event'}, name='Community Night', startDate=f'2026-12-{day:02}',
                 location={'@id':ref}) for day in (5, 12, 19)]


class SharedVenue(unittest.TestCase):
    def test_multiple_dates_in_the_same_graph(self):
        for root in ({'@graph':[HALL,{'@type':'ItemList','itemListElement':[{'item':e} for e in meetings()]}]},
                     {'mainEntity':{'@graph':[HALL,{'events':meetings()}]}},
                     {'@graph':[{'@graph':[HALL,{'mainEntity':meetings()}]}]},
                     {'@graph':[HALL,{'event':meetings(PAGE+'#hall')}]}):
            self.assertEqual([e['start'] for e in checked(markup(root))],
                             ['2026-12-05','2026-12-12','2026-12-19'])

    def test_graph_references_do_not_cross_containers_or_choose_between_places(self):
        main = {'mainEntity':meetings()}
        for graph in ([HALL, HALL, main],
                      [HALL,{'mainEntity':dict(HALL,address={'streetAddress':'999 Outside Ave'})},main], [HALL,{'@graph':[main]}],
                      [HALL,{'event':meetings(HOME+'wrong#hall')}],
                      [HALL,dict(HALL, **{'@id':PAGE+'#hall'}), main],
                      [dict(HALL,address={'streetAddress':'112 Main St'}),main],
                      [HALL,{'event':[dict(e, location={'@id':'#hall','address':{}}) for e in meetings()]}]):
            self.assertEqual(checked(markup({'@graph':graph})),[])
        self.assertEqual(checked(markup({'@graph':[HALL]})+markup({'@graph':[main]})),[])

    def test_cancellation_stays_specific_to_one_occurrence(self):
        rows=meetings()
        rows[0]['eventStatus']='https://schema.org/EventCancelled'
        result=checked(markup({'@graph':[HALL,{'itemListElement':rows}]}))
        self.assertEqual([e['start'] for e in result], ['2026-12-12','2026-12-19'])


class LinkedPrograms(unittest.TestCase):
    def pages(self, child, contents):
        index=HOME+'sitemap_index.xml'
        return {HOME:HEADER,HOME+'robots.txt':'User-agent: *\nAllow: /\nSitemap: '+index,
                index:'<sitemapindex><sitemap><loc>'+child+'</loc></sitemap></sitemapindex>',
                child:contents}

    def test_organizer_event_partition_supplies_leads_not_approvals(self):
        child=HOME+'tribe_events-sitemap.xml'
        doc='<urlset>'+''.join('<url><loc>'+HOME+s+'</loc></url>' for s in
             ('event/youth-program','event/private','event/logout','news','event/iftar'))+'</urlset>'
        rows,calls=run(self.pages(child,doc))
        self.assertCountEqual(rows,[HOME,HOME+'event/youth-program',HOME+'event/iftar'])
        self.assertEqual(calls.count(child),1)
        self.assertNotIn(HOME+'event/iftar',calls)

    def test_sitemap_and_feed_ignore_private_and_action_links(self):
        child=HOME+'event-sitemap.xml'
        paths=['event/'+v for v in ('cancel','payment','checkout','private-iftar','iftar-unsubscribe')]
        doc='<urlset>'+''.join('<url><loc>'+HOME+s+'</loc></url>' for s in paths)+'</urlset>'
        self.assertEqual(run(self.pages(child,doc))[0],[HOME])
        from test_overnight_programs import NEWS, FEED, rss
        self.assertEqual(run({HOME:HEADER+NEWS,FEED:rss(*paths)})[0],[HOME])

    def test_program_slugs_never_take_feed_slots(self):
        from test_overnight_programs import NEWS, FEED, rss
        html = HEADER+NEWS+'<a href="/summer-iftar">Learn more</a><a href="/fall-retreat">Learn more</a>'
        pages = {HOME:html, FEED:rss('/event/program','/event/older')}
        primary=[HOME,HOME+'event/program',HOME+'event/older']
        self.assertEqual(run(pages,include_extra=False)[0],primary)
        self.assertEqual(run(pages)[0][:3],primary)

    def test_empty_public_news_feed_and_event_map_can_coexist(self):
        from test_overnight_programs import NEWS, FEED, rss
        from urllib.error import HTTPError
        child=HOME+'event-sitemap.xml'
        pages=self.pages(child,'<urlset><url><loc>'+HOME+'event/talk</loc></url></urlset>')
        pages[HOME]+=NEWS
        for response in [rss(),rss('/news')]:
            rows,calls=run({**pages, FEED:response})
            self.assertIn(HOME+'event/talk',rows)
            self.assertEqual(calls.count(child),1)
        for response in [HTTPError(FEED,429,'stop',{},None), 'bad feed',rss('/event/lecture')]:
            rows,calls=run({**pages, FEED:response})
            self.assertNotIn(HOME+'sitemap_index.xml',calls)

    def test_sitemap_children_are_optional_and_strictly_bounded(self):
        for suffix in ('private/events-sitemap.xml','events-sitemap.xml?debug','post-sitemap.xml',
                       '../events-sitemap.xml','a/events-sitemap.xml'):
            child=HOME+suffix
            rows,calls=run(self.pages(child,'<urlset/>'))
            self.assertEqual(rows,[HOME])
            self.assertNotIn(child,calls)
        child=HOME+'wp-sitemap-posts-tribe_events-1.xml'
        for body in ['<!DOCTYPE xml><urlset/>','<sitemapindex><sitemap><loc>'+HOME+'events-sitemap.xml</loc></sitemap></sitemapindex>']:
            rows,calls=run(self.pages(child,body))
            self.assertEqual(rows,[HOME])
            self.assertEqual(calls.count(child),1)
            self.assertNotIn(HOME+'events-sitemap.xml',calls)
        pages=self.pages(child,'<urlset/>')
        pages[HOME+'robots.txt']+='\nDisallow: /wp-sitemap'
        self.assertNotIn(child,run(pages)[1])

    def test_dated_program_slugs_and_article_leads_are_optional(self):
        html=HEADER+''.join('<a href="/'+path+'">Learn more</a>' for path in
            ('winter-iftar','family-halaqah','youth-retreat','news','private/summer-iftar',
             'summer-iftar?token=secret','winter-iftar/delete','archive/retreat.mp4',
             'iftar-unsubscribe','private-iftar','cancel-iftar','delete-my-retreat'))
        rows,calls=run({HOME:html})
        self.assertCountEqual(rows,[HOME,HOME+'winter-iftar',HOME+'family-halaqah',HOME+'youth-retreat'])
        self.assertEqual(set(calls),{HOME,HOME+'robots.txt'})

    def test_next_day_rotation_does_not_repeat_a_fixed_subset(self):
        from test_overnight_programs import DAY
        from datetime import timedelta
        values = []
        for d in range(3):
            with patch.object(cc,'datetime') as clock:
                clock.now.return_value=DAY+timedelta(days=d)
                values.append(cc.rotate_details(list(range(12))))
        self.assertEqual(len(set(sum(values,[]))),12)

class WholeRoster(unittest.TestCase):
    def test_all_primary_reads_precede_the_bounded_extras_at_both_sizes(self):
        for size in (711, 2000):
            seeds = [f'https://site{n}.example.org/' for n in range(size)]
            seen, deferred_after = [], []
            def fixture(url, deadline, defer):
                seen.append(url)
                def additional():
                    deferred_after.append(len(seen))
                    return [dict(source_url=url, url=url+'event/'+str(i)) for i in range(4)]
                defer(additional)
                return [dict(source_url=url, url=url)]
            with patch.object(cc,'scan',fixture):
                result = cc.validate_result(cc.collect(seeds, fixture))
            self.assertCountEqual(seen,seeds)
            self.assertEqual(set(deferred_after),{size})
            self.assertEqual(result['coverage'],dict(required=size,successful=size))
            urls = [r['url'] for r in result['batch']['candidates']]
            self.assertEqual(urls[:size],seeds)
            self.assertEqual(len(urls),3*size+cc.EXTRA_DETAILS)

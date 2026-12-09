import sqlite3
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path

from app import create_app
from room_variants import apply, start


class OnlineGamesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.url = 'https://test.example'
        self.app = create_app(dict(TESTING=True, BASE_URL=self.url,
                                   DATABASE=str(Path(temporary.name) / 'games.sqlite3'),
                                   SECRET_KEY='test-online-games-' * 3))
        self.a, self.b, self.spectator = [self.app.test_client() for _ in range(3)]
        for client in (self.a,self.b,self.spectator):
            self.get(client,'/api/games/lobby')

    def get(self, client, path):
        return client.get(path,base_url=self.url)

    def post(self, client, path, data):
        token = self.get(client,'/api/session').json['csrfToken']
        return client.post(path,base_url=self.url,json=data,headers={'Origin':self.url,'X-CSRF-Token':token})

    def setup_room(self, mode, size, public, **data):
        data.setdefault('capacity',2)
        created = self.post(self.a,'/api/games/rooms',dict(mode=mode,size=size,public=public,**data))
        self.assertEqual(created.status_code,201,created.json)
        return '/api/games/rooms/' + created.json['code'], created.json

    def act(self, client, path, kind, **data):
        version = self.get(client,path).json['version']
        return self.post(client,path+'/action',{'version':version,'kind':kind,**data})

    def test_public_invite_join_spectate_win_line_and_rematch(self):
        path, room = self.setup_room('gomoku',15,True)
        self.assertEqual(self.get(self.b,'/api/games/lobby').json['rooms'][0]['code'],room['code'])
        self.assertEqual(self.act(self.a,path,'move',x=0,y=0).status_code,409)
        self.assertEqual(self.post(self.b,path+'/join',{}).json['side'],1)
        self.assertEqual(self.post(self.spectator,path+'/join',{}).status_code,409)
        self.assertEqual(self.act(self.spectator,path,'move',x=0,y=0).status_code,403)
        self.assertEqual(self.act(self.b,path,'move',x=1,y=1).status_code,422)
        version = self.get(self.a,path).json['version']
        self.assertEqual(self.act(self.a,path,'move',x=0,y=0).status_code,200)
        stale = self.post(self.b,path+'/action',dict(kind='move',x=0,y=1,version=version))
        self.assertEqual(stale.status_code,409)
        for x in range(4):
            self.assertEqual(self.act(self.b,path,'move',x=x,y=1).status_code,200)
            self.assertEqual(self.act(self.a,path,'move',x=x+1,y=0).status_code,200)
        watched = self.get(self.spectator,path).json
        self.assertEqual(watched['position']['winLine'],[{'x':0,'y':0},{'x':4,'y':0}])
        self.assertEqual(watched['position']['result'],{'winner':0,'reason':'five'})
        self.assertEqual(watched['totals'],[1,0,0])
        self.assertEqual(self.get(self.b,path+'?since='+str(watched['version'])).status_code,204)
        self.assertEqual(self.act(self.a,path,'rematch').json['round'],1)
        second = self.act(self.b,path,'rematch').json
        self.assertEqual((second['round'],second['side'],second['totals']), (2,0,[1,0,0]))
        self.assertEqual(self.act(self.a,path,'resign').json['totals'],[1,1,0])

    def test_private_go_room_score_approval_resets_when_dead_stones_change(self):
        path, room = self.setup_room('go',9,False)
        self.assertNotIn(room['code'],[r['code'] for r in self.get(self.b,'/api/games/lobby').json['rooms']])
        self.assertEqual(self.post(self.b,path+'/join',{}).status_code,200)
        self.assertEqual(self.act(self.a,path,'move',x=4,y=4).status_code,200)
        self.assertEqual(self.act(self.b,path,'pass').status_code,200)
        self.assertTrue(self.act(self.a,path,'pass').json['position']['scoring'])
        self.assertEqual(self.act(self.a,path,'approveScore').json['scoreVotes'],1)
        self.assertEqual(self.act(self.b,path,'dead',x=4,y=4).json['scoreVotes'],0)
        self.assertIsNone(self.act(self.b,path,'approveScore').json['position']['result'])
        result = self.act(self.a,path,'approveScore').json
        self.assertEqual(result['position']['estimate']['points'],{'black':0,'white':6.5})
        self.assertEqual(result['totals'],[0,1,0])
        self.assertEqual(result['position']['result']['reason'],'score')

    def test_chess_and_janggi_enforce_piece_movement(self):
        chess, _ = self.setup_room('chess',8,False)
        self.post(self.b,chess+'/join',{})
        self.assertEqual(self.act(self.a,chess,'move',x=4,y=6,toX=4,toY=3).status_code,422)
        self.assertEqual(self.act(self.a,chess,'move',x=4,y=6,toX=4,toY=4).json['position']['board'][4][4]['kind'],'p')
        janggi, _ = self.setup_room('janggi',9,False)
        self.post(self.b,janggi+'/join',{})
        self.assertEqual(self.act(self.a,janggi,'move',x=1,y=7,toX=1,toY=5).status_code,422)
        self.assertEqual(self.act(self.a,janggi,'move',x=0,y=6,toX=0,toY=5).json['position']['board'][5][0]['kind'],'pawn')

    def test_named_room_chat_and_last_tab_closes_even_with_spectator(self):
        path, room = self.setup_room('gomoku',15,True,name='저녁 대국',tab='a'*32)
        self.assertEqual(self.get(self.b,'/api/games/lobby').json['rooms'][0]['name'],'저녁 대국')
        joined = self.post(self.b,path+'/join',dict(tab='b'*32)).json
        self.assertEqual(self.post(self.a,path+'/presence',dict(tab='c'*32)).status_code,204)
        self.assertEqual(self.post(self.spectator,path+'/chat',dict(body='hi')).status_code,403)
        self.assertEqual(self.post(self.b,path+'/chat',dict(body='반가워요')).status_code,204)
        update = self.get(self.a,path+f"/sync?since={joined['version']}&chat=0&online=3").json
        self.assertNotIn('room',update)
        self.assertEqual(update['chat'][0]['body'],'반가워요')
        self.assertEqual(self.get(self.a,path+f"/sync?since={joined['version']}&chat={update['chatVersion']}&online=3").status_code,204)
        self.assertEqual(self.post(self.a,path+'/presence',dict(tab='a'*32,leave=True)).status_code,204)
        self.assertEqual(self.post(self.b,path+'/presence',dict(tab='b'*32,leave=True)).status_code,204)
        self.assertEqual(self.get(self.spectator,path+'/sync').json['online'],1)
        self.assertEqual(self.post(self.a,path+'/presence',dict(tab='c'*32,leave=True)).status_code,204)
        self.assertEqual(self.get(self.spectator,path+'/sync').status_code,404)
        self.assertNotIn(room['code'],[r['code'] for r in self.get(self.b,'/api/games/lobby').json['rooms']])

    def test_expired_presence_and_old_rooms_are_removed(self):
        path, room = self.setup_room('go',9,True)
        with closing(sqlite3.connect(self.app.config['DATABASE'])) as connection, connection:
            connection.execute('UPDATE game_rooms SET updated=0')
            connection.execute('UPDATE game_presence SET seen=0')
        self.assertEqual(self.get(self.a,path+'/sync').status_code,404)
        self.assertEqual(self.get(self.a,'/api/games/lobby').json['rooms'],[])

    def test_variant_actions_and_hidden_hands(self):
        for mode, size in [('color-rush',0),('route-race',7),('number-meld',0)]:
            with self.subTest(mode=mode):
                path, _ = self.setup_room(mode,size,False)
                self.post(self.b,path+'/join',{})
                spectator = self.get(self.spectator,path).json['position']
                self.assertNotIn('deck',spectator)
                self.assertNotIn('hands',spectator)
                if mode == 'route-race':
                    self.assertEqual(self.act(self.a,path,'variant',play='wall',**{'from':3,'to':10}).status_code,200)
                    self.assertEqual(self.act(self.b,path,'variant',play='step',to=45).status_code,422)
                    self.assertEqual(self.act(self.b,path,'variant',play='step',to=38).json['position']['pawns'],[3,38])
                    continue
                self.assertEqual(spectator['hand'],[])
                before = self.get(self.a,path).json['position']
                self.assertEqual(self.act(self.b,path,'variant',play='draw').status_code,422)
                self.assertEqual(self.act(self.a,path,'variant',play='draw').json['position']['counts'][0],len(before['hand'])+1)

    def test_new_rules_reject_blocked_route_and_invalid_number_groups(self):
        race = start('route-race',size=7)
        race['walls'] = [[2,3],[3,4]]
        self.assertFalse(apply(race,0,{'play':'wall','from':3,'to':10}))
        tiles = start('number-meld')
        tiles['hands'][0] = [['gold',7],['gold',8],['gold',9],['gold',10]]
        self.assertFalse(apply(tiles,0,{'play':'meld','cards':[0,0,2]}))
        self.assertTrue(apply(tiles,0,{'play':'meld','cards':[0,1,2]}))
        self.assertEqual(tiles['groups'][0],[['gold',7],['gold',8],['gold',9]])
        color = start('color-rush')
        color['hands'][0] = [[None,'*']]
        self.assertFalse(apply(color,0,{'play':'card','card':0}))
        self.assertTrue(apply(color,0,{'play':'card','card':0,'color':'jade'}))
        self.assertEqual(color['result']['winner'],0)

    def test_go_star_stones_persist_across_turns_and_captures(self):
        path, _ = self.setup_room('go',9,False)
        self.post(self.b,path+'/join',{})
        for client, x, y in ((self.a,4,4),(self.b,2,2),(self.a,1,2),(self.b,8,7),
                             (self.a,2,1),(self.b,8,6),(self.a,3,2),(self.b,8,5),(self.a,2,3)):
            self.assertEqual(self.act(client,path,'move',x=x,y=y).status_code,200)
        position = self.get(self.spectator,path).json['position']
        self.assertEqual(position['board'][4][4],'black')
        self.assertIsNone(position['board'][2][2])
        self.assertEqual(position['captures']['black'],1)
        self.assertNotIn('_goKeys',position)

    def test_gomoku_three_players_rotate_colors_and_third_player_wins(self):
        for mode,size in [('go',9),('chess',8),('janggi',9)]:
            response = self.post(self.a,'/api/games/rooms',dict(mode=mode,size=size,public=False,capacity=3))
            self.assertEqual(response.status_code,400)
        path, _ = self.setup_room('gomoku',15,True,capacity=3)
        second = self.post(self.b,path+'/join',{}).json
        self.assertFalse(second['ready'])
        self.assertEqual((second['count'],second['capacity']), (2,3))
        self.assertEqual(self.act(self.a,path,'move',x=0,y=0).status_code,409)
        third = self.post(self.spectator,path+'/join',{}).json
        self.assertEqual((third['seat'],third['side'],third['ready']), (2,2,True))
        self.assertEqual(self.get(self.a,path+'/sync').json['online'],7)
        self.assertEqual(self.act(self.spectator,path,'move',x=0,y=0).status_code,422)
        for x in range(5):
            for user,y in [(self.a,(x%2)*2),(self.b,4+(x%2)*2),(self.spectator,10)]:
                move = self.act(user,path,'move',x=x,y=y)
                self.assertEqual(move.status_code,200,move.json)
        self.assertEqual(move.json['position']['winLine'],[{'x':0,'y':10},{'x':4,'y':10}])
        self.assertEqual(move.json['position']['result']['winner'],2)
        self.assertEqual(move.json['totals'],[0,0,1,0])
        self.assertEqual(move.json['losses'],[1,1,0])
        for player in (self.a,self.b,self.spectator):
            new = self.act(player,path,'rematch').json
        self.assertEqual((new['round'],new['side']), (2,1))
        self.assertEqual(self.act(self.b,path,'resign').json['position']['turn'],1)
        self.assertEqual(self.act(self.spectator,path,'resign').json['position']['result']['winner'],2)

    def test_four_player_variants_deal_and_rotate_without_leaking_hands(self):
        fourth = self.app.test_client()
        self.get(fourth,'/api/games/lobby')
        for mode,size in [('color-rush',0),('number-meld',0),('route-race',7)]:
            with self.subTest(mode=mode):
                path,_ = self.setup_room(mode,size,False,capacity=4)
                for player in (self.b,self.spectator,fourth):
                    last = self.post(player,path+'/join',{}).json
                self.assertEqual((last['seat'],last['count'],last['ready']), (3,4,True))
                self.assertEqual(self.get(self.a,path+'/sync').json['online'],15)
                if mode == 'route-race':
                    self.assertEqual(last['position']['pawns'],[3,45,21,27])
                    self.assertEqual(self.act(self.a,path,'variant',play='step',to=10).json['position']['turn'],1)
                else:
                    self.assertNotIn('hands',last['position'])
                    self.assertNotIn('deck',last['position'])
                    out = self.act(self.b,path,'resign')
                    self.assertEqual(out.json['position']['out'],[1])
                    self.assertEqual(self.act(self.a,path,'variant',play='draw').json['position']['turn'],2)
                    self.assertEqual(self.act(self.spectator,path,'variant',play='draw').json['position']['turn'],3)
                    self.assertEqual(self.act(fourth,path,'variant',play='draw').json['position']['turn'],0)

    def test_host_ban_removes_seat_and_blocks_return_without_losing_other_players(self):
        path, created = self.setup_room('color-rush',0,True,capacity=3)
        self.post(self.b,path+'/join',{})
        self.post(self.spectator,path+'/join',{})
        last = self.act(self.a,path,'variant',play='draw').json
        self.assertEqual(self.post(self.b,path+'/ban',dict(seat=2,version=last['version'])).status_code,403)
        self.assertEqual(self.post(self.a,path+'/ban',dict(seat=1,version=last['version']-1)).status_code,409)
        changed = self.post(self.a,path+'/ban',dict(seat=1,version=last['version']))
        self.assertEqual(changed.status_code,200,changed.json)
        self.assertFalse(changed.json['ready'])
        self.assertEqual((changed.json['count'],changed.json['round']), (2,2))
        self.assertEqual(self.get(self.b,path+'/sync').json,{'banned':True})
        self.assertNotIn(created['code'],[room['code'] for room in self.get(self.b,'/api/games/lobby').json['rooms']])
        self.assertEqual(self.post(self.b,path+'/join',{}).status_code,403)
        self.assertEqual(self.post(self.b,path+'/chat',dict(body='test')).status_code,403)
        self.assertEqual(self.post(self.b,path+'/presence',{}).status_code,403)
        substitute = self.app.test_client()
        self.get(substitute,'/api/games/lobby')
        ready = self.post(substitute,path+'/join',{}).json
        self.assertEqual((ready['seat'],ready['ready']), (1,True))
        self.assertEqual(self.get(self.spectator,path).json['seat'],2)

    def test_multiplayer_wild_card_penalty_targets_next_active_player(self):
        state = start('color-rush',4)
        state['out'] = [1]
        color = state['color']
        state['hands'][0] = [[color,'+2'],[color,'3']]
        third = len(state['hands'][2])
        self.assertTrue(apply(state,0,{'play':'card','card':0}))
        self.assertEqual(state['turn'],2)
        self.assertEqual(len(state['hands'][2]),third+2)

    def flexible_room(self, mode, size):
        created = self.post(self.a,'/api/games/rooms',dict(mode=mode,size=size,public=True))
        self.assertEqual(created.status_code,201,created.json)
        self.assertTrue(created.json['flexible'])
        self.assertFalse(created.json['ready'])
        return '/api/games/rooms/'+created.json['code']

    def start_round(self, player, path):
        version = self.get(player,path).json['version']
        return self.post(player,path+'/start',dict(version=version))

    def test_manual_card_start_admits_late_player_only_at_round_boundary(self):
        path = self.flexible_room('color-rush',0)
        self.assertEqual(self.start_round(self.a,path).status_code,409)
        self.post(self.b,path+'/join',{})
        self.assertFalse(self.get(self.b,path).json['ready'])
        self.assertEqual(self.start_round(self.b,path).status_code,403)
        first = self.start_round(self.a,path).json
        self.assertEqual((first['capacity'],first['playSeats']), (4,[0,1]))
        self.assertEqual(first['position']['counts'],[7,7])
        self.assertEqual(self.start_round(self.a,path).status_code,409)
        entry = self.post(self.spectator,path+'/join',{}).json
        self.assertEqual(entry['seat'],2)
        self.assertIsNone(entry['side'])
        self.assertEqual(entry['position']['hand'],[])
        self.assertEqual(self.act(self.spectator,path,'variant',play='draw').status_code,403)
        self.assertEqual(self.get(self.spectator,path+'/sync').json['online'],7)
        result = self.act(self.b,path,'resign').json
        self.assertEqual((result['totals'][0],result['losses'][1],result['losses'][2]), (1,1,0))
        second = self.start_round(self.a,path).json
        self.assertEqual((second['round'],second['playSeats']), (2,[1,2,0]))
        waiting = self.get(self.spectator,path).json
        self.assertEqual(waiting['side'],1)
        self.assertEqual(len(waiting['position']['hand']),7)
        self.assertEqual(self.act(self.b,path,'variant',play='draw').status_code,200)
        self.assertEqual(self.act(self.spectator,path,'variant',play='draw').status_code,200)

    def test_full_two_player_room_rotates_waiting_players_into_the_next_round(self):
        path = self.flexible_room('go',9)
        self.post(self.b,path+'/join',{})
        self.assertEqual(self.start_round(self.a,path).json['playSeats'],[0,1])
        waiting = self.post(self.spectator,path+'/join',{}).json
        self.assertIsNone(waiting['side'])
        self.assertTrue(waiting['canJoin'])
        self.assertEqual(self.act(self.b,path,'resign').status_code,200)
        second = self.start_round(self.a,path).json
        self.assertCountEqual(second['playSeats'],[0,2])
        self.assertIsNone(self.get(self.b,path).json['side'])
        self.assertEqual(self.act(self.spectator,path,'move',x=4,y=4).status_code,200)
        self.assertEqual(self.act(self.spectator,path,'resign').status_code,200)
        self.assertCountEqual(self.start_round(self.a,path).json['playSeats'],[0,1])

    def test_banning_a_waiting_member_keeps_current_round_and_leaving_releases_queue_slot(self):
        path = self.flexible_room('gomoku',15)
        self.post(self.b,path+'/join',{})
        self.start_round(self.a,path)
        moved = self.act(self.a,path,'move',x=3,y=3).json
        registered = self.post(self.spectator,path+'/join',{}).json
        self.assertEqual(registered['seat'],2)
        removed = self.post(self.a,path+'/ban',dict(seat=2,version=registered['version'])).json
        self.assertEqual((removed['round'],removed['playSeats']), (moved['round'],moved['playSeats']))
        self.assertEqual(removed['position']['board'][3][3],'black')
        self.assertEqual(self.post(self.spectator,path+'/join',{}).status_code,403)
        another = self.app.test_client()
        self.get(another,'/api/games/lobby')
        self.assertEqual(self.post(another,path+'/join',{}).json['seat'],2)
        self.assertEqual(self.post(another,path+'/presence',dict(leave=True)).status_code,204)
        self.assertEqual(self.get(self.a,path).json['count'],2)
        self.assertIsNone(self.get(another,path).json['seat'])

    def test_start_skips_offline_members_and_respects_maximum_for_mode(self):
        path = self.flexible_room('gomoku',15)
        self.post(self.b,path+'/join',{})
        self.assertEqual(self.post(self.b,path+'/presence',dict(leave=True)).status_code,204)
        self.assertEqual(self.start_round(self.a,path).status_code,409)
        guests = [self.app.test_client() for _ in range(4)]
        for guest in guests:
            self.get(guest,'/api/games/lobby')
            self.assertEqual(self.post(guest,path+'/join',{}).status_code,200)
        match = self.start_round(self.a,path).json
        self.assertEqual(match['playSeats'],[0,1,2])
        self.assertEqual(match['position']['colors'],['black','white','coral'])
        self.assertIsNone(self.get(guests[2],path).json['side'])

    def test_four_player_route_uses_nine_cells_and_blocks_two_edges(self):
        path = self.flexible_room('route-race',9)
        fourth = self.app.test_client()
        self.get(fourth,'/api/games/lobby')
        for guest in (self.b,self.spectator,fourth):
            self.assertEqual(self.post(guest,path+'/join',{}).status_code,200)
        started = self.start_round(self.a,path).json
        self.assertEqual(started['playSeats'],[0,1,2,3])
        self.assertEqual(started['position']['boardSize'],9)
        self.assertEqual(started['position']['pawns'],[4,76,36,44])
        wall = self.act(self.a,path,'variant',play='wall',row=0,column=3,direction='horizontal').json['position']
        self.assertEqual(wall['walls'],[[3,12],[4,13]])
        self.assertEqual(wall['fences'],[[0,3,'horizontal']])
        self.assertEqual(wall['barriers'],[3,4,4,4])
        for row,column,direction in [(0,3,'vertical'),(0,4,'horizontal'),(8,3,'horizontal')]:
            blocked = self.act(self.b,path,'variant',play='wall',row=row,column=column,direction=direction)
            self.assertEqual(blocked.status_code,422)
        for guest, destination in [(self.b,67),(self.spectator,37),(fourth,43)]:
            self.assertEqual(self.act(guest,path,'variant',play='step',to=destination).status_code,200)
        self.assertEqual(self.act(self.a,path,'variant',play='step',to=13).status_code,422)

    def test_two_segment_wall_preserves_a_path_for_all_four_players(self):
        race = start('route-race',4)
        wall = dict(play='wall',row=0,direction='vertical')
        self.assertTrue(apply(race,0,wall | dict(column=2)))
        self.assertTrue(apply(race,1,wall | dict(column=4)))
        self.assertFalse(apply(race,2,wall | dict(direction='horizontal',column=3)))
        self.assertEqual(race['barriers'],[3,3,4,4])
        self.assertEqual(len(race['walls']),4)

    def test_tile_table_can_split_and_extend_groups_atomically(self):
        state = start('number-meld')
        state['opened'][0] = True
        state['groups'] = [[['jade',rank] for rank in range(1,7)]]
        state['hands'][0] = [['gold',3],['coral',3],['jade',7],['indigo',3],['jade',11],['jade',12],[None,'*']]
        def table(index):
            return dict(source='table',group=0,index=index)
        def hand(index):
            return dict(source='hand',index=index)
        split = [[table(index) for index in range(3)], [table(index) for index in range(3,6)]+[hand(2)],
                 [hand(0),hand(1),hand(3)]]
        original = deepcopy(state)
        self.assertFalse(apply(state,0,dict(play='layout',layout=split[1:])))
        duplicated = [[table(0),table(0),table(2)],*split[1:]]
        self.assertFalse(apply(state,0,dict(play='layout',layout=duplicated)))
        self.assertEqual(state,original)
        self.assertTrue(apply(state,0,dict(play='layout',layout=split)))
        self.assertEqual(state['groups'][0],[['jade',1],['jade',2],['jade',3]])
        self.assertEqual(state['groups'][1][-1],['jade',7])
        self.assertEqual(state['hands'][0],[['jade',11],['jade',12],[None,'*']])

    def test_multiple_opening_groups_and_star_edge_rule(self):
        state = start('number-meld')
        state['groups'] = [[['gold',8],['gold',9],['gold',10]]]
        state['hands'][0] = [[color,rank] for color in ('jade','coral') for rank in (3,4,5)]
        state['hands'][0].append([None,'*'])
        refs = [dict(source='hand',index=index) for index in range(6)]
        self.assertFalse(apply(state,0,dict(play='layout',layout=[refs[:3]])))
        self.assertTrue(apply(state,0,dict(play='layout',layout=[refs[:3],refs[3:]])))
        self.assertEqual(len(state['groups']),3)
        self.assertEqual(state['hands'][0],[[None,'*']])
        state['turn'] = 0
        state['hands'][0] = [['jade',10],['jade',12],[None,'*']]
        self.assertFalse(apply(state,0,dict(play='meld',cards=[0,1,2])))
        state['hands'][0][0] = ['jade',11]
        self.assertTrue(apply(state,0,dict(play='meld',cards=[0,1,2])))
        self.assertEqual(state['groups'][-1],[[None,'*'],['jade',11],['jade',12]])
